"""Reproduce the final poster's retail timing grid from released traces."""

import json
from dataclasses import replace
from pathlib import Path
from statistics import mean

from quota_spec.benchmark import run_batches
from quota_spec.models import Call, Step, Task
from quota_spec.policies import (
    CurrentCapacity,
    FixedReserve,
    NoSpeculation,
    QuotaGuard,
    UsageForecastReserve,
)

EVIDENCE = Path(__file__).resolve().parents[1] / "docs/evidence/poster"
POLICIES = {
    "no_speculation": NoSpeculation,
    "current_capacity": CurrentCapacity,
    "fixed_reserve": FixedReserve,
    "quota_guard": QuotaGuard,
    "usage_reserve": UsageForecastReserve,
}
METRICS = (
    "mean_completion_s",
    "p95_completion_s",
    "mean_required_wait_s",
    "used_speculations",
    "unused_speculative_calls",
)


def call(record):
    return Call(**record) if record is not None else None


def load_traces(path):
    tasks = []
    for row in json.loads(path.read_text()):
        steps = tuple(
            Step(
                **{
                    **step,
                    "required": call(step["required"]),
                    "candidate": call(step["candidate"]),
                }
            )
            for step in row["steps"]
        )
        tasks.append(
            Task(**{**row, "steps": steps, "final_candidate": call(row["final_candidate"])})
        )
    return tasks


def configure(tasks, tool_time, *, speculate):
    return tuple(
        replace(
            task,
            steps=tuple(
                replace(
                    step,
                    duration_s=tool_time if step.quota_required else 0.0,
                    candidate=step.candidate if speculate else None,
                    candidate_duration_s=tool_time,
                    candidate_delay_s=step.candidate_delay_s if speculate else 0.0,
                )
                for step in task.steps
            ),
            final_candidate=task.final_candidate if speculate else None,
            final_candidate_duration_s=tool_time if speculate and task.final_candidate else 0.0,
            final_candidate_delay_s=task.final_candidate_delay_s if speculate else 0.0,
        )
        for task in tasks
    )


def replay(tasks, settings):
    results = {}
    for tool_time in settings["service_times_s"]:
        controlled = configure(tasks, tool_time, speculate=True)
        no_speculation = configure(tasks, tool_time, speculate=False)
        for quota in settings["quota_choices"]:
            # The configured tasks already distinguish metered tools from local steps.
            profile = (
                "retail",
                settings["workers"],
                quota,
                settings["quota_window_s"],
                settings["arrivals"],
                None,
            )
            cell = {}
            for label, policy in POLICIES.items():
                inputs = no_speculation if label == "no_speculation" else controlled
                rows = [
                    run_batches(inputs, profile, seed, policy(), tool_time, nonblocking=True)
                    for seed in settings["seeds"]
                ]
                cell[label] = {metric: mean(row[metric] for row in rows) for metric in METRICS}
            results[f"{tool_time}s_{quota}"] = cell
    return results


def main():
    summary = json.loads((EVIDENCE / "modern-model-results.json").read_text())
    settings = summary["retail"]
    results = replay(load_traces(EVIDENCE / "retail-timing-inputs.json"), settings)
    if results != settings["profiles"]:
        raise SystemExit("Replay differs from the released retail result grid")
    print("Verified all 45 retail policy results against the released poster data.")


if __name__ == "__main__":
    main()
