"""Compare three branch policies with the same frozen indexed QA actions."""

import argparse
import json
import math
import time
from dataclasses import replace
from pathlib import Path
from statistics import mean

from .admission import AdmissionConfig, PredictiveAdmission
from .artifacts import write_json
from .benchmark import (
    DEADLINE_S,
    METRICS,
    PROFILES,
    SEEDS,
    guess_metrics,
    run_batches,
    strip_candidates,
)
from .experiments import bootstrap_ci
from .models import load_tasks
from .policies import NoSpeculation, UsageForecastReserve
from .prediction import HistoryPredictor
from .refill_reserve import RefillDemand, RefillReserve
from .replay import percentile
from .search import sha256_json

DEVELOPMENT_SEEDS = (3, 13, 23)
SPILL_LIMITS = (0.0, 0.05, 0.10, 0.20, 0.35, 0.50)


class TimedUsageReserve(UsageForecastReserve):
    """Preserve the cleanup usage rule and expose the modeled dispatch delay."""

    def __init__(self, decision_charge_s):
        super().__init__()
        self.overhead_s = decision_charge_s

    def admit(self, state):
        started = time.perf_counter()
        admitted = super().admit(state)
        self.last_decision["decision_wall_s"] = time.perf_counter() - started
        return admitted


def compare(traces, *, fixed_charges=None):
    development, evaluation = (load_tasks(traces[split]) for split in ("development", "evaluation"))
    if not development or not evaluation:
        raise ValueError("Both input splits must be nonempty")
    ids = [task.task_id for task in (*development, *evaluation)]
    if len(set(ids)) != len(ids):
        raise ValueError("Development and evaluation require unique and disjoint task IDs")
    durations = [step.duration_s for task in development for step in task.steps]
    if not durations:
        raise ValueError("At least one development tool call is required")
    service_estimate = mean(durations)
    history = HistoryPredictor.fit(development)
    clean = tuple(strip_candidates(task) for task in evaluation)
    profiles = {}
    runs = []
    for profile in PROFILES:
        name, agents, capacity, window, arrival, service = profile
        demand = RefillDemand.from_tasks(development, tool_duration_s=service)
        config = AdmissionConfig(
            samples=8, horizon_s=window, overhead_s=0, nonblocking_admission=True
        )

        def run(tasks, seed, policy, *, timed=None):
            return run_batches(
                tasks, profile, seed, policy, service_estimate, nonblocking=True, timed=timed
            )

        calibrated = {}
        if fixed_charges is not None:
            calibrated = fixed_charges[name]
        else:
            calibration = {
                "indexed": PredictiveAdmission(history, config),
                "cleanup": TimedUsageReserve(0),
                "combined": RefillReserve(demand, 0.05, decision_charge_s=0),
            }
            for label, policy in calibration.items():
                timings = []
                run(development, DEVELOPMENT_SEEDS[0], policy, timed=timings)
                p95 = percentile(timings, 0.95)
                # Round up to 10 microseconds so tiny timing differences are not overinterpreted.
                calibrated[label] = max(1, math.ceil(p95 * 100_000)) / 100_000

        def refill(limit, *, own_only=False):
            return RefillReserve(
                demand, limit, own_only=own_only, decision_charge_s=calibrated["combined"]
            )

        tuned = [
            {
                "limit": limit,
                "mean_completion_s": mean(
                    run(development, seed, refill(limit))["mean_completion_s"]
                    for seed in DEVELOPMENT_SEEDS
                ),
            }
            for limit in SPILL_LIMITS
        ]
        best = min(tuned, key=lambda item: item["mean_completion_s"])["limit"]
        paired = {}
        for seed in SEEDS:
            indexed = replace(config, seed=seed, overhead_s=calibrated["indexed"])
            for label, policy in (
                ("no_speculation", NoSpeculation()),
                ("indexed", PredictiveAdmission(history, indexed)),
                ("cleanup", TimedUsageReserve(calibrated["cleanup"])),
                ("combined", refill(best)),
                ("combined_own_only", refill(best, own_only=True)),
            ):
                metrics = run(clean if label == "no_speculation" else evaluation, seed, policy)
                runs.append({"profile": name, "policy": label, "seed": seed, **metrics})
                paired.setdefault(label, []).append(metrics)

        profiles[name] = {
            "agents": agents,
            "capacity": capacity,
            "window_s": window,
            "arrival": arrival,
            "overridden_service_s": service,
            "decision_charge_s": calibrated,
            "spill_limit": best,
            "development_scores": tuned,
            "policy_means": {
                label: {
                    **{key: mean(row[key] for row in rows) for key in METRICS},
                    "quota_valid": all(row["quota_valid"] for row in rows),
                }
                for label, rows in paired.items()
            },
            "combined_minus": {
                label: {
                    key: bootstrap_ci(
                        [a[key] - b[key] for a, b in zip(paired["combined"], rows, strict=True)]
                    )
                    for key in METRICS
                }
                for label, rows in paired.items()
                if label != "combined"
            },
        }

    return {
        "method": "Paired scheduler-only replay on identical indexed QA actions and menu guesses",
        "policy_definitions": {
            "indexed": "Indexed parent cross-agent sampled rollout",
            "cleanup": "Cleanup parent default usage-rate reserve, using the common replay",
            "combined": "Indexed guesses and async replay with fitted cross-agent refill reserve",
            "combined_own_only": "Same refill rule and spill limit using owner demand alone",
            "no_speculation": "Shared required actions with no candidates or their generation time",
        },
        "development_tasks": len(development),
        "evaluation_tasks": len(evaluation),
        "input_sha256": sha256_json(traces),
        "development_seeds": DEVELOPMENT_SEEDS,
        "evaluation_seeds": SEEDS,
        "deadline_since_arrival_s": DEADLINE_S,
        "bootstrap_unit": "Paired whole-seed runs over the same evaluation tasks",
        "guess_metrics": guess_metrics(evaluation),
        "profiles": profiles,
    }, runs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--fixed-charges-from", type=Path, help="Reuse a prior comparison's charges"
    )
    args = parser.parse_args()
    try:
        charges = None
        if args.fixed_charges_from:
            previous = json.loads(args.fixed_charges_from.read_text())
            charges = {name: p["decision_charge_s"] for name, p in previous["profiles"].items()}
        summary, rows = compare(json.loads(args.traces.read_text()), fixed_charges=charges)
        args.output.mkdir(parents=True, exist_ok=True)
        write_json(args.output / "summary.json", summary)
        write_json(args.output / "runs.json", rows)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Saved {len(rows)} quota-checked replay runs to {args.output}")


if __name__ == "__main__":
    main()
