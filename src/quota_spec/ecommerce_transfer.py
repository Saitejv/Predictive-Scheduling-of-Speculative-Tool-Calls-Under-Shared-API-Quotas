"""Key-free retail latency and quota replay for the course poster."""

import argparse
import hashlib
import socket
from itertools import product
from pathlib import Path
from statistics import mean
from unittest.mock import patch

from .artifacts import append_json, write_json
from .benchmark import run_batches, strip_candidates
from .ecommerce import METRICS, READ_ONLY_TOOLS, SEEDS, load_tau_bench_tasks, restrict_prefetches
from .experiments import bootstrap_ci
from .policies import CurrentCapacity, FixedReserve, NoSpeculation, QuotaGuard, UsageForecastReserve

POLICIES = {
    "none": NoSpeculation,
    "all": CurrentCapacity,
    "fixed": FixedReserve,
    "usage": UsageForecastReserve,
    "quota_guard": QuotaGuard,
}
WORKERS = 4
WINDOW_S = 5.0
CAPACITIES = (4, 8, 12)
TOOL_TIMES_S = (0.25, 2.0, 3.0)
PAIR_METRICS = ("mean_completion_s", "p95_completion_s", "mean_required_wait_s")
UPSTREAM_REVISION = "dc938b9ef7474caf07fe4ad16549c1fa8c7d268c"


def summarize_cell(rows):
    paired = {(row["source"], row["seed"], row["policy"]): row for row in rows}
    policy_means = {}
    comparisons = {}
    for policy in POLICIES:
        samples = [row for row in rows if row["policy"] == policy]
        policy_means[policy] = {key: mean(row[key] for row in samples) for key in METRICS}
        comparisons[policy] = {
            key: bootstrap_ci(
                [row[key] - paired[row["source"], row["seed"], "none"][key] for row in samples]
            )
            for key in PAIR_METRICS
        }
    return {"policies": policy_means, "paired_order_differences_s": comparisons}


def study(sources: dict[str, Path], output: Path):
    cohorts = {}
    metadata = {}
    for label, source in sources.items():
        development, evaluation = load_tau_bench_tasks(source)
        ids = {task.task_id for task in evaluation}
        if len(ids) != len(evaluation) or not ids.isdisjoint(task.task_id for task in development):
            raise ValueError(f"{label} has duplicate or overlapping evaluation tasks")
        if len(ids) != 57:
            raise ValueError(f"{label} has {len(ids)} evaluation tasks, expected 57")
        cohorts[label] = restrict_prefetches(evaluation)
        metadata[label] = {
            "source": str(source),
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "evaluation_ids": sorted(ids),
        }

    output.mkdir(parents=True, exist_ok=False)
    rows_by_profile = {}
    with (
        patch.object(socket.socket, "connect", side_effect=AssertionError("Offline replay")),
        patch.object(socket.socket, "connect_ex", side_effect=AssertionError("Offline replay")),
    ):
        for label, evaluation in cohorts.items():
            no_guesses = tuple(strip_candidates(task) for task in evaluation)
            for seconds, capacity in product(TOOL_TIMES_S, CAPACITIES):
                profile = ("retail_transfer", WORKERS, capacity, WINDOW_S, "burst", seconds)
                rows = rows_by_profile.setdefault((seconds, capacity), [])
                for seed, policy in product(SEEDS, POLICIES):
                    tasks = no_guesses if policy == "none" else evaluation
                    metrics = run_batches(
                        tasks, profile, seed, POLICIES[policy](), seconds, nonblocking=True
                    )
                    row = {
                        "source": label,
                        "seed": seed,
                        "policy": policy,
                        "tool_s": seconds,
                        "capacity": capacity,
                        **{key: metrics[key] for key in METRICS},
                    }
                    rows.append(row)
                    append_json(output / "evaluation.jsonl", row)

    report = {
        "protocol": {
            "status": "Exploratory offline transfer sweep with no retail-trace policy fitting",
            "effect": "Mean task time since arrival to a burst batch; inter-batch gaps excluded",
            "workers": WORKERS,
            "refill_window_s": WINDOW_S,
            "capacities": CAPACITIES,
            "modeled_tool_service_s": TOOL_TIMES_S,
            "quota": "Every launched tool call consumes one slot from a shared fixed five-second window",
            "orders": SEEDS,
            "arrival": "burst in four-task groups",
            "scope": "Saved retailer actions and guesses; speculative calls restricted to read-only lookups; generation timing and provider bills are not measured",
            "analysis": "Equal-weight means over two recorded model sets and five paired orders each; the model sets can overlap in underlying task IDs",
            "fixed_reserve_slots": 1,
            "sources": metadata,
            "bench_inputs": {
                "think_scale": 0.1,
                "upstream_revision": UPSTREAM_REVISION,
                "read_only_tools": sorted(READ_ONLY_TOOLS),
            },
            "overlapping_evaluation_task_ids": len(
                set.intersection(*(set(item["evaluation_ids"]) for item in metadata.values()))
            ),
        },
        "profiles": [
            {
                "tool_s": seconds,
                "capacity": capacity,
                **summarize_cell(rows),
                "by_source": {
                    label: summarize_cell([row for row in rows if row["source"] == label])
                    for label in sources
                },
            }
            for (seconds, capacity), rows in sorted(rows_by_profile.items())
        ],
    }
    write_json(output / "summary.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gemini", type=Path, required=True, help="Pinned Gemini retail traces")
    parser.add_argument(
        "--gpt-nano", type=Path, required=True, help="Pinned GPT-5 nano retail traces"
    )
    parser.add_argument("--output", type=Path, required=True, help="New results directory")
    args = parser.parse_args()
    study({"gemini_2_5_flash": args.gemini, "gpt_5_nano": args.gpt_nano}, args.output)
    print(f"Saved retail replay results to {args.output}")


if __name__ == "__main__":
    main()
