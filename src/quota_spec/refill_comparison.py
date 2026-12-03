"""Compare three branch policies with the same frozen indexed QA actions."""

import argparse
import json
import math
import random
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
from .refill_reserve import ArrivalReserve, RefillDemand, RefillReserve
from .replay import percentile
from .search import sha256_json

DEVELOPMENT_SEEDS = (3, 13, 23)
SPILL_LIMITS = (0.0, 0.05, 0.10, 0.20, 0.35, 0.50)
ARRIVAL_GRACE_WINDOWS = (0.25, 0.5, 1.0)
CONFIRMATION_PROFILES = ("base", "four_agent_staggered", "slower_tool_sensitivity")
BOOTSTRAP_METRICS = ("mean_completion_s", "p95_completion_s", "deadline_misses")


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


def arrival_policy(demand, limit, profile, grace, charge):
    return RefillReserve(
        demand, limit, decision_charge_s=charge, arrivals=ArrivalReserve(profile[1], grace)
    )


def tune_arrivals(development, service_estimate, protocols):
    """Lock one arrival rule across profiles using development tasks only."""
    clean = tuple(strip_candidates(task) for task in development)
    baselines = {
        (profile[0], seed): run_batches(
            clean, profile, seed, NoSpeculation(), service_estimate, nonblocking=True
        )["mean_completion_s"]
        for profile in PROFILES
        for seed in DEVELOPMENT_SEEDS
    }
    scores = {}
    for grace in ARRIVAL_GRACE_WINDOWS:
        deltas = []
        for profile in PROFILES:
            demand, calibrated, _, spill_limit = protocols[profile[0]]
            policy = arrival_policy(demand, spill_limit, profile, grace, calibrated["arrival"])
            for seed in DEVELOPMENT_SEEDS:
                candidate = run_batches(
                    development, profile, seed, policy, service_estimate, nonblocking=True
                )
                deltas.append(candidate["mean_completion_s"] - baselines[profile[0], seed])
        scores[grace] = mean(deltas)
    return min(scores, key=scores.get), scores


def arrival_bootstrap(evaluation, profile, service_estimate, demand, calibrated, limit, grace):
    """Resample whole questions and rerun their interactions within each batch."""
    rng = random.Random(585)
    contrasts = {metric: [] for metric in BOOTSTRAP_METRICS}
    for _ in range(100):
        tasks = tuple(
            replace(task, task_id=f"{task.task_id}#{index}")
            for index, task in enumerate(rng.choices(evaluation, k=len(evaluation)))
        )
        clean = tuple(strip_candidates(task) for task in tasks)
        deltas = {metric: [] for metric in BOOTSTRAP_METRICS}
        for seed in (7, 17, 27):
            candidate = run_batches(
                tasks,
                profile,
                seed,
                arrival_policy(demand, limit, profile, grace, calibrated["arrival"]),
                service_estimate,
                nonblocking=True,
            )
            baseline = run_batches(
                clean, profile, seed, NoSpeculation(), service_estimate, nonblocking=True
            )
            for metric in BOOTSTRAP_METRICS:
                deltas[metric].append(candidate[metric] - baseline[metric])
        for metric, values in deltas.items():
            contrasts[metric].append(mean(values))
    return {
        metric: {
            "low": percentile(values, 0.025),
            "high": percentile(values, 0.975),
            "resamples": len(values),
        }
        for metric, values in contrasts.items()
    }


def compare(traces, *, fixed_charges=None, arrival_aware=False, confirmation=None):
    development, evaluation = (load_tasks(traces[split]) for split in ("development", "evaluation"))
    if not development or not evaluation:
        raise ValueError("Both input splits must be nonempty")
    original_evaluation = evaluation
    if confirmation is not None:
        evaluation = load_tasks(confirmation["evaluation"])
        if not evaluation:
            raise ValueError("Confirmation requires nonempty evaluation traces")
        if {task.task_id for task in evaluation} & {task.task_id for task in original_evaluation}:
            raise ValueError("Confirmation and original evaluation tasks must be disjoint")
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
    protocols = {}
    for profile in PROFILES:
        name, _, _, window, _, service = profile
        demand = RefillDemand.from_tasks(development, tool_duration_s=service)
        config = AdmissionConfig(
            samples=8, horizon_s=window, overhead_s=0, nonblocking_admission=True
        )

        def run(tasks, seed, policy, *, timed=None):
            return run_batches(
                tasks,
                profile,
                seed,
                policy,
                service_estimate,
                nonblocking=True,
                timed=timed,
            )

        calibrated = {}
        if fixed_charges is not None:
            calibrated = dict(fixed_charges[name])

        calibration = {
            "indexed": PredictiveAdmission(history, config),
            "cleanup": TimedUsageReserve(0),
            "combined": RefillReserve(demand, 0.05, decision_charge_s=0),
        }
        if arrival_aware:
            calibration["arrival"] = arrival_policy(demand, 0.05, profile, 0.5, 0)
        for label, policy in calibration.items():
            if label not in calibrated:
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
        protocols[name] = demand, calibrated, tuned, best

    grace, grace_scores = (
        tune_arrivals(development, service_estimate, protocols) if arrival_aware else (None, None)
    )
    for profile in PROFILES:
        name, agents, capacity, window, arrival, service = profile
        demand, calibrated, tuned, best = protocols[name]
        config = AdmissionConfig(samples=8, horizon_s=window, nonblocking_admission=True)
        paired = {}
        for seed in SEEDS:
            indexed = replace(config, seed=seed, overhead_s=calibrated["indexed"])
            policies = {
                "no_speculation": NoSpeculation(),
                "indexed": PredictiveAdmission(history, indexed),
                "cleanup": TimedUsageReserve(calibrated["cleanup"]),
                "combined": RefillReserve(demand, best, decision_charge_s=calibrated["combined"]),
                "combined_own_only": RefillReserve(
                    demand, best, own_only=True, decision_charge_s=calibrated["combined"]
                ),
            }
            if arrival_aware:
                for name_with_arrivals in ("arrival_aware", "arrival_aware_known"):
                    policies[name_with_arrivals] = arrival_policy(
                        demand, best, profile, grace, calibrated["arrival"]
                    )
            for label, policy in policies.items():
                metrics = run_batches(
                    clean if label == "no_speculation" else evaluation,
                    profile,
                    seed,
                    policy,
                    service_estimate,
                    nonblocking=True,
                    submitted_together=label == "arrival_aware_known",
                )
                runs.append({"profile": name, "policy": label, "seed": seed, **metrics})
                paired.setdefault(label, []).append(metrics)

        def paired_deltas(treatment):
            return {
                label: {
                    key: bootstrap_ci(
                        [a[key] - b[key] for a, b in zip(paired[treatment], rows, strict=True)]
                    )
                    for key in METRICS
                }
                for label, rows in paired.items()
                if label != treatment
            }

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
            "combined_minus": paired_deltas("combined"),
        }
        if arrival_aware:
            profiles[name]["arrival_aware_minus"] = paired_deltas("arrival_aware")
            if name in CONFIRMATION_PROFILES:
                profiles[name]["arrival_question_bootstrap_minus_no_speculation"] = (
                    arrival_bootstrap(
                        evaluation, profile, service_estimate, demand, calibrated, best, grace
                    )
                )

    summary = {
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
    }
    if arrival_aware:
        summary["arrival_protocol"] = {
            "grace_windows": grace,
            "development_mean_deltas_s": grace_scores,
            "tuning_objective": "Mean latency relative to no speculation, weighted equally by profile and development order",
            "development_sha256": sha256_json(traces["development"]),
            "confirmation_sha256": sha256_json(confirmation) if confirmation is not None else None,
            "question_bootstrap_profiles": CONFIRMATION_PROFILES,
            "question_bootstrap_orders": (7, 17, 27),
        }
        summary["policy_definitions"].update(
            arrival_aware="Combined reserve with one slot for recent arrivals while worker slots remain",
            arrival_aware_known="Combined reserve counting explicitly submitted tasks waiting to start",
        )
    return summary, runs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--fixed-charges-from", type=Path, help="Reuse a prior comparison's charges"
    )
    parser.add_argument("--arrival-aware", action="store_true")
    parser.add_argument(
        "--confirmation-traces",
        type=Path,
        help="Evaluate disjoint questions while keeping the original development traces",
    )
    args = parser.parse_args()
    try:
        charges = None
        if args.fixed_charges_from:
            previous = json.loads(args.fixed_charges_from.read_text())
            charges = {name: p["decision_charge_s"] for name, p in previous["profiles"].items()}
        confirmation = (
            json.loads(args.confirmation_traces.read_text()) if args.confirmation_traces else None
        )
        if confirmation is not None and not args.arrival_aware:
            raise ValueError("Use --arrival-aware with --confirmation-traces")
        summary, rows = compare(
            json.loads(args.traces.read_text()),
            fixed_charges=charges,
            arrival_aware=args.arrival_aware,
            confirmation=confirmation,
        )
        args.output.mkdir(parents=True, exist_ok=True)
        write_json(args.output / "summary.json", summary)
        write_json(args.output / "runs.json", rows)
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Saved {len(rows)} quota-checked replay runs to {args.output}")


if __name__ == "__main__":
    main()
