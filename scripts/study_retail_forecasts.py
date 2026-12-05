"""Replay Retail with development-only History Forecast and exact Jev responses."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

from replay_poster_retail import EVIDENCE, configure, load_traces, replay

from quota_spec.adapters import JevPredictor
from quota_spec.admission import AdmissionConfig, PredictiveAdmission
from quota_spec.artifacts import append_json, write_json
from quota_spec.ecommerce import DEFAULT_RESULTS_PATH, load_tau_bench_tasks, restrict_prefetches
from quota_spec.prediction import HistoryPredictor, bounded_context
from quota_spec.probability_calibration import ProbabilityCalibration
from quota_spec.tape_forecasts import TapeBankPredictor, digest

CONTEXT = "progress"
TASK = "Retail customer support. A required search is any quota-metered retail tool call."


class CollectRetailForecasts:
    """Fill an exact phase-entry bank as the deterministic replay requests contexts."""

    measured_overhead = False

    def __init__(self, history, cache, output):
        self.history = history
        self.provider = JevPredictor(history, context=CONTEXT, timeout_s=12)
        self.cache, self.output = cache, output
        self.spent = 0.0

    def begin_decision(self):
        self.decision_overhead_s = 0.0

    def predict(self, state, agent):
        frozen = replace(agent, phase_since_s=state.now_s)
        context = bounded_context(state, frozen, CONTEXT)
        context["elapsed_s"] = 0
        key = digest(context)
        if key not in self.cache:
            if len(self.cache) >= 800 or self.spent + 0.01 > 0.25:
                raise RuntimeError("Retail Jev forecast collection reached its budget")
            try:
                result = self.provider.predict(state, frozen)
            except ValueError as exc:
                record = self.provider.records[-1]
                raise RuntimeError(
                    f"Retail Jev forecast failed (HTTP {record.get('http_status')})"
                ) from exc
            record = self.provider.records[-1]
            if record["cost_usd"] is None:
                raise RuntimeError("Retail Jev provider did not report cost")
            self.spent += record["cost_usd"]
            row = {
                "context": context,
                "reuse": result.reuse_probability,
                "next": result.next_probability,
                "continues": result.continue_probability,
                "latency_s": record["latency_s"],
                "telemetry": record,
                "failure": None,
            }
            self.cache[key] = row
            append_json(self.output / "responses.jsonl", row)
        row = self.cache[key]
        self.decision_overhead_s = max(self.decision_overhead_s, row["latency_s"])
        return replace(
            self.history.predict(state, agent),
            reuse_probability=row["reuse"],
            next_probability=row["next"],
            continue_probability=row["continues"],
        )


class CalibratedRetailForecasts:
    measured_overhead = False

    def __init__(self, predictor, calibration):
        self.predictor = predictor
        self.calibration = calibration

    def begin_decision(self):
        self.predictor.begin_decision()

    @property
    def decision_overhead_s(self):
        return self.predictor.decision_overhead_s

    def predict(self, state, agent):
        return self.calibration.transform(self.predictor.predict(state, agent))


def strict_admission(predictor, *, own_only=False):
    class StrictAdmission(PredictiveAdmission):
        def admit(self, state):
            agents = tuple(
                replace(agent, observed_at_s=state.now_s) for agent in state.snapshot.agents
            )
            state = replace(state, snapshot=replace(state.snapshot, agents=agents))
            result = super().admit(state)
            if self.last_decision.get("fallback"):
                raise RuntimeError(self.last_decision["reason"])
            return result

    return StrictAdmission(
        predictor, AdmissionConfig(samples=16, nonblocking=True), own_only=own_only
    )


def retail_development(development_path):
    tasks = load_traces(EVIDENCE / "retail-timing-inputs.json")
    evaluation_ids = {f"tau-{task.task_id}" for task in tasks}
    development, _ = load_tau_bench_tasks(development_path)
    development = restrict_prefetches(
        tuple(t for t in development if t.task_id not in evaluation_ids)
    )
    if not development:
        raise ValueError("Retail development set is empty after excluding evaluation task IDs")
    return development


def study(
    development_path, output, bank_path, collect_jev, calibration_path=None, *, pre_gate=False
):
    if calibration_path and not bank_path:
        raise ValueError("Retail calibration requires a Retail Jev forecast bank")
    output.mkdir(parents=True, exist_ok=False)
    development = retail_development(development_path)
    tasks = load_traces(EVIDENCE / "retail-timing-inputs.json")
    tasks = tuple(replace(t, task_context=TASK) for t in tasks)
    source = json.loads((EVIDENCE / "modern-model-results.json").read_text())["retail"]
    results = {}
    records = {}
    collector = None
    bank_config = {"mode": CONTEXT, "development": sorted(t.task_id for t in development)}
    if bank_path:
        bank = json.loads(bank_path.read_text())
        if bank.pop("sha256") != digest(bank) or not bank["complete"]:
            raise ValueError("Invalid seed Retail Jev forecast bank")
        records = bank["responses"]
        bank_config = bank["config"]
    if calibration_path:
        calibrated = ProbabilityCalibration(json.loads(calibration_path.read_text()))
        if (
            set(calibrated.artifact["development_ids"]) != {task.task_id for task in development}
            or calibrated.artifact["context"] != bank_config["mode"]
            or calibrated.artifact["model"] not in bank_config["models"]
        ):
            raise ValueError("Retail calibration and forecast bank differ")

    for service in source["service_times_s"]:
        history = HistoryPredictor.fit(configure(development, service, speculate=True))
        policies = {"history_full": lambda: strict_admission(history)}
        if collect_jev:
            if collector is None:
                collector = CollectRetailForecasts(history, records, output)
                if (
                    bank_config.get("models")
                    and collector.provider.model not in bank_config["models"]
                ):
                    raise ValueError("Configured Jev model differs from the Retail seed bank")
            collector.history = collector.provider.history = history
            predictor = collector
        elif bank_path:
            predictor = TapeBankPredictor(history, bank_path)
        if collect_jev or bank_path:
            policies.update(
                jev_full=lambda: strict_admission(predictor),
                jev_own=lambda: strict_admission(predictor, own_only=True),
            )
        if calibration_path:
            calibrated_predictor = CalibratedRetailForecasts(predictor, calibrated)
            policies.update(
                calibrated_jev_full=lambda: strict_admission(calibrated_predictor),
                calibrated_jev_own=lambda: strict_admission(calibrated_predictor, own_only=True),
            )
        settings = {**source, "service_times_s": [service]}
        results.update(replay(tasks, settings, policies=policies, pre_gate=pre_gate))
        print(f"Validated Retail at {service:g} s per tool", flush=True)
    if collect_jev:
        bank = {
            "complete": True,
            "config": {**bank_config, "models": [collector.provider.model]},
            "responses": records,
        }
        write_json(output / "jev-bank.json", {**bank, "sha256": digest(bank)})
    write_json(
        output / "summary.json",
        {
            "development_source": str(development_path),
            "development_tasks": len(development),
            "evaluation_tasks": len(tasks),
            "context": CONTEXT,
            "forecast_contexts": len(records),
            "calibration_sha256": calibrated.artifact["sha256"] if calibration_path else None,
            "jev_collection_cost_usd": sum(r["telemetry"]["cost_usd"] for r in records.values()),
            "profiles": results,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", type=Path, default=DEFAULT_RESULTS_PATH)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jev-bank", type=Path)
    parser.add_argument("--collect-jev", action="store_true")
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--pre-gate-all", action="store_true")
    args = parser.parse_args()
    study(
        args.development,
        args.output,
        args.jev_bank,
        args.collect_jev,
        args.calibration,
        pre_gate=args.pre_gate_all,
    )
