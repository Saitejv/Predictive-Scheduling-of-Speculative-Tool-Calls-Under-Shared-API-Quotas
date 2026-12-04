"""Compare phase-conditioned refill admission with fixed reserves and saved Jev."""

import argparse
import json
import random
import socket
from itertools import product
from pathlib import Path
from statistics import mean
from unittest.mock import patch

from .admission import AdmissionConfig, PredictiveAdmission
from .artifacts import append_json, source_hashes, write_json
from .forecast_study import TimedHistory, validate
from .frozen_replay import FrozenReplay, load_dataset, scheduling_options
from .matched_context_study import CalibratedBank
from .policies import CurrentCapacity, FixedReserve, NoSpeculation, UsageForecastReserve
from .probability_calibration import ProbabilityCalibration
from .refill_reserve import RefillDemand, RefillReserve
from .replay import percentile

# (Workers, quota, window seconds, Search override). Native durations by default.
REGIMES = (
    (1, 1_000_000, 3, None),
    (2, 12, 3, None),
    (4, 12, 3, None),
    (4, 8, 5, None),
    (8, 12, 3, None),
    (8, 12, 5, None),
    (4, 8, 5, 3.0),
    (8, 12, 3, 3.0),
)
THREE_SECOND_REGIMES = (
    (4, 12, 3, 3.0),
    (4, 8, 5, 3.0),
    (8, 12, 3, 3.0),
)
DEV_SEEDS = (110, 111, 112)
EVAL_SEEDS = (410, 411, 412, 413, 414)
TUNING = {
    "fixed": tuple(product((0, 1, 2, 3, 4, 6), (2, 4, None))),
    "refill": tuple(product((0.05, 0.2, 0.4, 0.65, 0.9), (2, 4, None))),
}


def study(dataset, bank, calibration, output, *, regimes=REGIMES):
    tapes = load_dataset(dataset)["tapes"]
    development, evaluation = tapes[:20], tapes[20:]
    history = TimedHistory(development)
    calibrated = ProbabilityCalibration(json.loads(calibration.read_text()))
    if not evaluation or set(calibrated.artifact["development_ids"]) != set(history.training_ids):
        raise ValueError("Expected the calibration's own development split and evaluation tapes")
    output.mkdir(parents=True, exist_ok=False)
    write_json(
        output / "protocol.json",
        {
            "dataset": str(dataset),
            "bank": str(bank),
            "calibration": str(calibration),
            "development_ids": history.training_ids,
            "evaluation_ids": [t["task_id"] for t in evaluation],
            "regimes": regimes,
            "development_seeds": DEV_SEEDS,
            "evaluation_seeds": EVAL_SEEDS,
            "tuning": TUNING,
            "objective": "Minimum development mean task finish from batch arrival at zero",
            "source_sha256": source_hashes(),
        },
    )

    def run(ordered, regime, seed, family, parameter, steps, split):
        workers, capacity, window, service = regime
        if family == "none":
            policy = NoSpeculation()
        elif family in ("all", "all_step4"):
            policy = CurrentCapacity()
        elif family == "usage":
            policy = UsageForecastReserve()
        elif family == "fixed":
            policy = FixedReserve(parameter)
        elif family in ("refill", "refill_own"):
            policy = RefillReserve(demand[service], parameter, own_only=family == "refill_own")
        else:
            predictor = CalibratedBank(history, bank, calibrated) if family == "jev" else history
            policy = PredictiveAdmission(
                predictor, AdmissionConfig(samples=32, seed=seed, nonblocking=True)
            )
        result = FrozenReplay(
            ordered,
            capacity,
            window,
            max_active_agents=workers,
            tool_duration_s=service,
            max_candidate_age=7,
            suppress_known_calls=True,
            revalidate_reset=True,
            max_generation_step=steps,
            **scheduling_options("overlap"),
        ).run(policy)
        validate(result, ordered, capacity, window, workers)
        metrics = result["metrics"]
        finishes = list(metrics["task_finish_s"].values())
        row = {
            "regime": regime,
            "seed": seed,
            "family": family,
            "parameter": parameter,
            "step_budget": steps,
            "mean_queued_s": mean(finishes),
            "p95_queued_s": percentile(finishes, 0.95),
            **{k: v for k, v in metrics.items() if not isinstance(v, (list, dict))},
        }
        if split == "evaluation":
            row["task_finish_s"] = metrics["task_finish_s"]
        append_json(output / f"{split}.jsonl", row)
        return row

    def orders(tapes, seeds):
        for seed in seeds:
            ordered = list(tapes)
            random.Random(seed).shuffle(ordered)
            yield seed, ordered

    demand = {service: RefillDemand(development, service) for _, _, _, service in regimes}
    selections = []
    with (
        patch.object(socket.socket, "connect", side_effect=AssertionError("Offline study")),
        patch.object(socket.socket, "connect_ex", side_effect=AssertionError("Offline study")),
    ):
        for regime in regimes:
            selected = {}
            for family, options in TUNING.items():
                scores = {}
                for parameter, steps in options:
                    scores[parameter, steps] = mean(
                        run(ordered, regime, seed, family, parameter, steps, "development")[
                            "mean_queued_s"
                        ]
                        for seed, ordered in orders(development, DEV_SEEDS)
                    )
                selected[family] = min(scores, key=scores.get)
            selections.append({"regime": regime, **selected})
            print("Locked", selections[-1], flush=True)
        write_json(output / "selection.json", selections)
        summary = []
        for selection in selections:
            regime = selection["regime"]
            options = {
                "none": (None, None),
                "all": (None, None),
                "all_step4": (None, 4),
                "usage": (None, 4),
                "jev": (None, 4),
                "history": (None, 4),
                "fixed": selection["fixed"],
                "refill": selection["refill"],
                "refill_own": selection["refill"],
            }
            results = {}
            for family, (parameter, steps) in options.items():
                rows = [
                    run(ordered, regime, seed, family, parameter, steps, "evaluation")
                    for seed, ordered in orders(evaluation, EVAL_SEEDS)
                ]
                results[family] = {
                    key: mean(row[key] for row in rows)
                    for key in (
                        "mean_queued_s",
                        "p95_queued_s",
                        "mean_completion_s",
                        "p95_completion_s",
                        "answer_makespan_s",
                        "resource_makespan_s",
                        "mean_required_wait_s",
                        "unused_speculative_calls",
                        "predictor_overhead_s",
                    )
                }
            summary.append({"regime": regime, "metrics": results})
            print("Evaluated", regime, flush=True)
        write_json(output / "summary.json", summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--bank", type=Path, required=True)
    parser.add_argument("--calibration", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--three-second-only", action="store_true", help="Run the poster’s three 3-second profiles."
    )
    args = parser.parse_args()
    regimes = THREE_SECOND_REGIMES if args.three_second_only else REGIMES
    study(args.dataset, args.bank, args.calibration, args.output, regimes=regimes)


if __name__ == "__main__":
    main()
