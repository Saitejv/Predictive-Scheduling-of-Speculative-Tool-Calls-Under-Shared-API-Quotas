"""Offline shared-quota replay benchmark for upstream tau-bench e-commerce traces."""

import argparse
import json
from dataclasses import replace
from pathlib import Path
from statistics import mean

from .admission import AdmissionConfig, PredictiveAdmission
from .benchmark import run_batches, strip_candidates
from .experiments import bootstrap_ci
from .models import Call, Step, Task
from .policies import CurrentCapacity, NoSpeculation, QuotaGuard
from .prediction import HistoryPredictor
from .refill_reserve import ArrivalReserve, RefillDemand, RefillReserve

DEFAULT_RESULTS_PATH = Path(
    "tmp/speculative-action-upstream/e-commerce/tau-bench/results/"
    "gemini-2.5-flash_low_no_check_0-115_0920194916.json"
)

PROFILES = (
    ("four_agent_burst", 4, 4, 5.0, "burst", 0.25),
    ("four_agent_staggered", 4, 4, 5.0, "staggered", 0.25),
    ("eight_agent_tight", 8, 5, 5.0, "burst", 0.25),
)
SEEDS = (7, 17, 27, 37, 47)
READ_ONLY_TOOLS = frozenset(
    {
        "get_order_details",
        "get_product_details",
        "get_user_details",
        "find_user_id_by_email",
        "find_user_id_by_name_zip",
        "list_all_product_types",
    }
)
METRICS = (
    "mean_completion_s",
    "p95_completion_s",
    "mean_required_wait_s",
    "used_speculations",
    "unused_speculative_calls",
)


def _canonical_call(function_payload: dict) -> Call:
    name = str(function_payload["name"])
    raw_args = function_payload.get("arguments", "{}")
    try:
        parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
        args_json = json.dumps(parsed, sort_keys=True, ensure_ascii=False)
    except Exception:
        args_json = json.dumps({"raw": str(raw_args)}, sort_keys=True, ensure_ascii=False)
    return Call(name, args_json)


def _first_speculative_call(guesser_entry: dict) -> Call | None:
    for decider in guesser_entry.get("deciders", ()):
        for step in decider.get("trajectory", ()):
            output = step.get("output") or {}
            tool_calls = output.get("tool_calls") if isinstance(output, dict) else None
            if tool_calls:
                return _canonical_call(tool_calls[0]["function"])
    return None


def tau_bench_item_to_task(
    item: dict,
    *,
    tool_duration_s: float = 0.25,
    intra_turn_think_s: float = 0.5,
    think_scale: float = 0.1,
) -> Task | None:
    """Convert one tau-bench result trajectory into a quota_spec Task."""
    traj = item.get("traj", ())
    typing_times = list(item.get("user_typing_time", ()))
    user_turn_index = 0
    pending_think = 0.0
    required_entries: list[tuple[int, float, Call]] = []

    for idx, entry in enumerate(traj):
        role = entry.get("role")
        if role == "user":
            raw_think = (
                float(typing_times[user_turn_index]) if user_turn_index < len(typing_times) else 1.0
            )
            user_turn_index += 1
            pending_think += max(0.05, raw_think * think_scale)
        elif role == "assistant" and entry.get("tool_calls"):
            for tc_idx, tc in enumerate(entry["tool_calls"]):
                think_s = pending_think if tc_idx == 0 and pending_think > 0 else intra_turn_think_s
                pending_think = 0.0
                required_entries.append((idx, think_s, _canonical_call(tc["function"])))

    if not required_entries:
        return None

    candidates_by_step: dict[int, Call] = {}
    for guesser_entry in item.get("guesser_logs", ()):
        turn_id = guesser_entry.get("turn_id")
        if turn_id is None:
            continue
        spec_call = _first_speculative_call(guesser_entry)
        if spec_call is None:
            continue
        for step_idx, (traj_idx, _, _) in enumerate(required_entries):
            if traj_idx > turn_id:
                candidates_by_step.setdefault(step_idx, spec_call)
                break

    steps = tuple(
        Step(
            think_s=think_s,
            required=req_call,
            duration_s=tool_duration_s,
            candidate=candidates_by_step.get(step_idx),
            candidate_duration_s=tool_duration_s,
        )
        for step_idx, (_, think_s, req_call) in enumerate(required_entries)
    )
    return Task(task_id=f"tau-{item['task_id']}", arrival_s=0.0, steps=steps)


def load_tau_bench_tasks(
    path: Path = DEFAULT_RESULTS_PATH,
    *,
    tool_duration_s: float = 0.25,
    think_scale: float = 0.1,
) -> tuple[tuple[Task, ...], tuple[Task, ...]]:
    """Load tau-bench trajectories and split deterministically into dev and eval."""
    raw = json.loads(path.read_text())
    tasks = [
        task
        for item in raw
        if (
            task := tau_bench_item_to_task(
                item, tool_duration_s=tool_duration_s, think_scale=think_scale
            )
        )
        is not None
    ]
    development = tuple(task for idx, task in enumerate(tasks) if idx % 2 == 0)
    evaluation = tuple(task for idx, task in enumerate(tasks) if idx % 2 == 1)
    return development, evaluation


def restrict_prefetches(tasks: tuple[Task, ...]) -> tuple[Task, ...]:
    """Keep all required actions and limit optional calls to read-only lookups."""
    return tuple(
        replace(
            task,
            steps=tuple(
                replace(step, candidate=None, candidate_duration_s=0.0, candidate_delay_s=0.0)
                if step.candidate is not None and step.candidate.tool not in READ_ONLY_TOOLS
                else step
                for step in task.steps
            ),
        )
        for task in tasks
    )


def guess_hit_rate(tasks: tuple[Task, ...]) -> dict[str, float | int]:
    """Count guesses matching a required call at or after the proposed step."""
    guesses = 0
    matches = 0
    for task in tasks:
        future_calls = set()
        for step in reversed(task.steps):
            future_calls.add(step.required)
            if step.candidate is not None:
                guesses += 1
                matches += step.candidate in future_calls
    return {
        "tasks": len(tasks),
        "required_calls": sum(len(t.steps) for t in tasks),
        "speculative_guesses": guesses,
        "exact_matches": matches,
        "match_rate": matches / max(1, guesses),
    }


def evaluate_ecommerce(path: Path = DEFAULT_RESULTS_PATH) -> dict:
    """Compare shared-quota scheduling policies on recorded tau-bench traces."""
    development, evaluation = load_tau_bench_tasks(path)
    development = restrict_prefetches(development)
    evaluation = restrict_prefetches(evaluation)
    clean_eval = tuple(strip_candidates(task) for task in evaluation)
    history = HistoryPredictor.fit(development)

    summary_profiles = {}
    for profile in PROFILES:
        name, agents, capacity, window_s, _, service_s = profile
        demand = RefillDemand.from_tasks(
            development, tool_duration_s=service_s, all_quota_tools=True
        )
        config = AdmissionConfig(
            samples=8, horizon_s=window_s, overhead_s=0.001, nonblocking_admission=True
        )
        paired: dict[str, list[dict]] = {}
        for seed in SEEDS:
            policies = {
                "no_speculation": NoSpeculation(),
                "current_capacity": CurrentCapacity(),
                "predictive": PredictiveAdmission(history, config),
                "refill_reserve": RefillReserve(demand, 0.05, decision_charge_s=0.0),
                "arrival_refill_reserve": RefillReserve(
                    demand,
                    0.0,
                    decision_charge_s=0.0,
                    arrivals=ArrivalReserve(agents, 0.25),
                ),
                "quota_guard": QuotaGuard(),
            }
            for label, policy in policies.items():
                metrics = run_batches(
                    clean_eval if label == "no_speculation" else evaluation,
                    profile,
                    seed,
                    policy,
                    service_s,
                    nonblocking=True,
                )
                paired.setdefault(label, []).append(metrics)

        summary_profiles[name] = {
            "agents": agents,
            "capacity": capacity,
            "window_s": window_s,
            "policies": {
                label: {key: mean(row[key] for row in rows) for key in METRICS}
                for label, rows in paired.items()
            },
            "vs_no_speculation": {
                label: {
                    key: bootstrap_ci(
                        [
                            a[key] - b[key]
                            for a, b in zip(rows, paired["no_speculation"], strict=True)
                        ]
                    )
                    for key in ("mean_completion_s", "p95_completion_s", "mean_required_wait_s")
                }
                for label, rows in paired.items()
                if label != "no_speculation"
            },
        }

    return {
        "source": str(path),
        "development_stats": guess_hit_rate(development),
        "evaluation_stats": guess_hit_rate(evaluation),
        "profiles": summary_profiles,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_RESULTS_PATH)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    result = evaluate_ecommerce(args.input)
    text = json.dumps(result, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
