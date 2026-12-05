"""Collect exact phase-entry Jev inputs for the two recorded HotpotQA drafts."""

import argparse
import concurrent.futures
import json
import math
from dataclasses import replace
from pathlib import Path

from quota_spec.artifacts import append_json, write_json
from quota_spec.frozen_forecasts import as_call
from quota_spec.frozen_replay import load_dataset
from quota_spec.models import AgentState, Call, Observation
from quota_spec.pooled_jev import JevHTTPPool, PooledJevPredictor
from quota_spec.prediction import bounded_context
from quota_spec.tape_forecasts import TapeHistory, digest


def forecast_contexts(tapes, bank, mode):
    guesses = {}
    for rows in bank.values():
        for row in rows:
            guesses.setdefault(row["task_id"], set()).update(row["queries"])
    for tape in tapes:
        tid, steps = tape["task_id"], tape["steps"]
        for index in range(len(steps)):
            for phase in ("thinking", "running", "queued"):
                boundary = index + int(phase != "thinking")
                history = tuple(as_call(s["action"]) for s in steps[:boundary])
                agent = AgentState(
                    tid,
                    0,
                    index,
                    phase,
                    0,
                    task_context=tape["question"],
                    history=history[-8:],
                    result_excerpt=steps[index - 1]["observed_excerpt"] if index else "",
                    intent=(steps[boundary - 1]["thought"] or "") if boundary else "",
                )
                peer = Observation(0, "__peer__", index, Call.search("[omitted]"), 1, 0)
                yield bounded_context(peer, agent, mode), peer, agent
                earliest = index + (1 if phase == "thinking" else 2)
                seen = {s["query"] for s in steps[:boundary] if s["tool"] == "search"}
                for query, window in sorted(guesses.get(tid, ())):
                    if window <= earliest and query not in seen:
                        owner = replace(peer, task_id=tid, candidate=Call.search(query))
                        yield bounded_context(owner, agent, mode), owner, agent


def collect(dataset, drafts, history_dataset, reference, output, workers, max_usd):
    if workers < 1 or not math.isfinite(max_usd) or max_usd <= 0:
        raise ValueError("Use a positive worker count and finite positive budget")
    reference = json.loads(reference.read_text())["config"]
    mode, model = reference["mode"], reference["model"]
    tapes = load_dataset(dataset)["tapes"]
    dev_ids = set(reference["development"])
    development = [t for t in load_dataset(history_dataset)["tapes"] if t["task_id"] in dev_ids]
    if len(development) != len(dev_ids) or dev_ids.intersection(t["task_id"] for t in tapes):
        raise ValueError("Forecast development and evaluation tapes must be complete and disjoint")
    history = TapeHistory(development)
    bank = json.loads(drafts.read_text())
    # Retain source steps so the collector only asks about drafts that could exist by then.
    indexed = {}
    for name, rows in bank.items():
        indexed[name] = [
            {**row, "queries": [(q, row["target_step"]) for q in row["queries"]]} for row in rows
        ]
    contexts = {digest(c): (c, s, a) for c, s, a in forecast_contexts(tapes, indexed, mode)}
    if not contexts:
        raise ValueError("No Jev contexts were generated")
    output.mkdir(parents=True, exist_ok=True)
    records = output / "forecast-responses.jsonl"
    responses = dict(
        (digest(value["context"]), value)
        for value in (map(json.loads, records.read_text().splitlines()) if records.exists() else [])
    )
    pending = [k for k in sorted(contexts) if k not in responses]
    print(f"Collecting {len(pending)} of {len(contexts)} Jev contexts", flush=True)
    spent = sum(r["telemetry"]["cost_usd"] for r in responses.values())
    with JevHTTPPool(connections=workers) as pool:

        def predict(key):
            context, state, agent = contexts[key]
            predictor = PooledJevPredictor(
                history, pool=pool, model=model, context=mode, timeout_s=30
            )
            forecast = predictor.predict(state, agent)
            record = predictor.records[-1]
            if record["cost_usd"] is None:
                raise RuntimeError("Jev provider did not report a charge")
            return key, {
                "context": context,
                "reuse": forecast.reuse_probability,
                "next": forecast.next_probability,
                "continues": forecast.continue_probability,
                "failure": None,
                "latency_s": record["latency_s"],
                "telemetry": {"cost_usd": record["cost_usd"]},
            }

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            for first in range(0, len(pending), workers):
                batch = pending[first : first + workers]
                if spent + 0.01 * len(batch) > max_usd:
                    raise RuntimeError("Jev collection reached its cost bound")
                futures = [executor.submit(predict, k) for k in batch]
                failures = []
                for future in concurrent.futures.as_completed(futures):
                    try:
                        key, row = future.result()
                    except (ValueError, RuntimeError) as exc:
                        failures.append(str(exc))
                        continue
                    append_json(records, row)
                    responses[key] = row
                    spent += row["telemetry"]["cost_usd"]
                if failures:
                    raise RuntimeError(
                        f"Jev collection interrupted ({len(failures)} requests failed). Resume with the same output directory."
                    )
                if first % (workers * 10) == 0 or first + workers >= len(pending):
                    print(f"Saved {len(responses)}/{len(contexts)} forecasts", flush=True)
    if responses.keys() != contexts.keys():
        raise ValueError("Saved forecasts do not match the requested exact contexts")
    payload = {
        "complete": True,
        "config": {"mode": mode, "model": model, "development": sorted(dev_ids)},
        "responses": responses,
    }
    write_json(output / "bank.json", {**payload, "sha256": digest(payload)})
    print(f"Recorded forecast charge: ${spent:.6f}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--draft-bank", type=Path, required=True)
    parser.add_argument("--history-dataset", type=Path, required=True)
    parser.add_argument("--reference-bank", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--max-usd", type=float, default=0.50)
    args = parser.parse_args()
    collect(
        args.dataset,
        args.draft_bank,
        args.history_dataset,
        args.reference_bank,
        args.output,
        args.workers,
        args.max_usd,
    )
