"""Fit Jev probability calibration on Retail development traces only."""

import argparse
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from study_retail_forecasts import CONTEXT, TASK, retail_development

from quota_spec.adapters import JevPredictor
from quota_spec.artifacts import write_json
from quota_spec.ecommerce import DEFAULT_RESULTS_PATH
from quota_spec.models import AgentState, Call, Observation
from quota_spec.prediction import HistoryPredictor, bounded_context
from quota_spec.probability_calibration import fit_bins
from quota_spec.tape_forecasts import digest


def anonymize(task):
    identities = {}

    def call(value):
        if value is None:
            return None
        index = identities.setdefault(value, len(identities))
        return Call(value.tool, json.dumps({"identity": index}))

    return replace(
        task,
        steps=tuple(
            replace(step, required=call(step.required), candidate=call(step.candidate))
            for step in task.steps
        ),
    )


def cases(development):
    for task in development:
        steps = anonymize(task).steps
        for index, step in enumerate(steps):
            past = tuple(s.required for s in steps[:index])
            contexts = [("thinking", past, index, None)]
            if step.candidate is not None:
                contexts.append(("thinking", past, index, step.candidate))
            if step.quota_required:
                contexts.append(("running", (*past, step.required), index + 1, None))
            for phase, observed, boundary, candidate in contexts:
                owner = task.task_id if candidate is not None else "other"
                agent = AgentState(
                    task.task_id, 0, index, phase, 0, task_context=TASK, history=observed[-8:]
                )
                state = Observation(0, owner, index, candidate or step.required, 1, 0)
                future = [s.required for s in steps[boundary:] if s.quota_required]
                labels = {"next": bool(future)}
                if future:
                    labels["continues"] = len(future) > 1
                    if candidate is not None:
                        labels["reuse"] = candidate == future[0]
                yield state, agent, labels


def fit(source, evaluation_bank, output):
    development = retail_development(source)
    bank = json.loads(evaluation_bank.read_text())
    if bank.pop("sha256") != digest(bank) or not bank["complete"]:
        raise ValueError("Invalid Retail evaluation forecast bank")
    if set(bank["config"]["development"]) != {task.task_id for task in development}:
        raise ValueError("Retail forecast bank and calibration development split differ")
    (model,) = bank["config"]["models"]
    history = HistoryPredictor.fit(development)
    examples, unique = [], {}
    for state, agent, labels in cases(development):
        key = digest(bounded_context(state, agent, CONTEXT))
        unique.setdefault(key, (state, agent))
        examples.append((key, labels))
    lock = threading.Lock()
    spent = reserved = 0.0

    def collect(item):
        nonlocal spent, reserved
        key, (state, agent) = item
        with lock:
            if spent + reserved + 0.01 > 0.25:
                raise RuntimeError("Retail calibration forecast budget exhausted")
            reserved += 0.01
        provider = JevPredictor(history, context=CONTEXT, model=model, timeout_s=12)
        forecast = provider.predict(state, agent)
        usage = provider.records[-1]
        if usage["cost_usd"] is None:
            raise RuntimeError("Retail calibration forecast cost unavailable")
        with lock:
            reserved -= 0.01
            spent += usage["cost_usd"]
        return key, {
            "reuse": forecast.reuse_probability,
            "next": forecast.next_probability,
            "continues": forecast.continue_probability,
        }

    with ThreadPoolExecutor(max_workers=8) as pool:
        forecasts = dict(pool.map(collect, unique.items()))
    pairs = {
        name: [(forecasts[key][name], labels[name]) for key, labels in examples if name in labels]
        for name in ("next", "continues", "reuse")
    }
    artifact = {
        "version": 1,
        "model": model,
        "context": CONTEXT,
        "development_ids": list(history.training_ids),
        "maps": {name: fit_bins(values) for name, values in pairs.items()},
        "development_label_counts": {name: len(values) for name, values in pairs.items()},
        "forecast_contexts": len(forecasts),
        "collection_cost_usd": spent,
    }
    write_json(output, {**artifact, "sha256": digest(artifact)})
    print(f"Fitted Retail calibration from {len(forecasts)} unique development contexts.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", type=Path, default=DEFAULT_RESULTS_PATH)
    parser.add_argument("--evaluation-bank", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fit(args.development, args.evaluation_bank, args.output)
