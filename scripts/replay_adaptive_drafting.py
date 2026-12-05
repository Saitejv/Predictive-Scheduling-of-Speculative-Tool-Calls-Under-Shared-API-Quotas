"""Compare quota-aware draft scheduling on the two saved HotpotQA cohorts."""

import argparse
import json
import random
import re
import statistics
from pathlib import Path

from audit_poster_prediction import METRICS, verify_baseline
from replay_admission_policies import verify_fixed_work
from replay_same_actor_paths import (
    MAX_GENERATION_STEP,
    SEEDS,
    SETTINGS,
    draft_window_coverage,
    make_provider,
)

from quota_spec.artifacts import write_json
from quota_spec.forecast_study import validate
from quota_spec.frozen_replay import FrozenReplay, load_dataset, scheduling_options
from quota_spec.policies import NoSpeculation, QuotaGuard

EVIDENCE = Path("docs/evidence/poster")
COHORTS = (
    (32, "results/unused-luna-32-cohort", EVIDENCE / "hotpotqa-thought-draft-bank.json"),
    (
        80,
        "results/quota-win-2026-11-15-replication-cohort",
        Path("results/eval_80_draft_bank.json"),
    ),
)
REFERENCE = "direct_w2_quota_guard_ranked_two"
COMPARISON_QUESTION = re.compile(
    r"\b(?:both|same|versus|compared)\b|^\s*(?:which|who)\b.*\bor\b", re.I
)
RULES = {
    "standard": "Run the saved Direct draft throughout with up to two candidates.",
    "first_turn_fast": "With fast search, draft only at the first turn. With slow search, use standard drafting.",
    "comparison_fast": "With fast search, draft at the first turn and later on comparison questions. For later drafts, keep up to one title explicitly named in the question. With slow search, use standard drafting.",
    "first_turn_under_pressure": "With fast search and at most 1.5 quota slots per worker per window, draft only at the first turn. Otherwise use standard drafting.",
    "comparison_under_pressure": "With fast search and at most 1.5 quota slots per worker per window, use the comparison question rule. Otherwise use standard drafting.",
}


def compare_cohort(size, dataset, bank_path):
    tapes = load_dataset(dataset)["tapes"][-size:]
    bank = json.loads(bank_path.read_text())
    windows, coverage = draft_window_coverage(tapes, bank, ("direct_w2",))
    if len(tapes) != size or not windows or (size == 32 and coverage["excluded_windows"]):
        raise ValueError("Unexpected cohort or draft coverage")
    reference = json.loads((EVIDENCE / f"prediction-audit-{size}.json").read_text())["settings"]
    base_costs = json.loads((EVIDENCE / "admission-with-draft-precheck.json").read_text())[
        "baseline_by_workload_usd"
    ]
    actor_cost = base_costs["hotpotqa_drafting" if size == 32 else "hotpotqa_admission"]
    queries = {t["task_id"]: t["question"] for t in tapes}
    first = {key for key in windows if key[1] == 0}
    comparison = first | {key for key in windows if COMPARISON_QUESTION.search(queries[key[0]])}
    original = bank["direct_w2"]
    filtered = [
        row
        if row["target_step"] == 1
        else {
            **row,
            "queries": [
                title
                for title in row["queries"]
                if re.search(rf"(?<!\w){re.escape(title)}(?!\w)", queries[row["task_id"]], re.I)
            ][:1],
        }
        for row in original
    ]
    provider = make_provider(original)
    comparison_provider = make_provider(filtered)
    median_search = statistics.median(
        step["tool_duration_s"]
        for tape in tapes
        for step in tape["steps"]
        if step["tool"] == "search"
    )
    results = {}
    for setting, workers, capacity, window_s, service in SETTINGS:
        # Uses a service estimate known to the scheduler, never an individual future Search time.
        expected_search = median_search if service is None else service
        fast = expected_search < 1.0
        pressure = capacity / workers <= 1.5
        standard = (provider, windows)
        first_turn = (provider, first)
        comparison_only = (comparison_provider, comparison)
        configurations = {
            "standard": standard,
            "first_turn_fast": first_turn if fast else standard,
            "comparison_fast": comparison_only if fast else standard,
            "first_turn_under_pressure": first_turn if fast and pressure else standard,
            "comparison_under_pressure": comparison_only if fast and pressure else standard,
        }
        runs = {"no_speculation": []}
        for seed in SEEDS:
            ordered = list(tapes)
            random.Random(seed).shuffle(ordered)
            common = {
                **scheduling_options("overlap"),
                "max_active_agents": workers,
                "tool_duration_s": service,
                "max_candidate_age": 7,
                "max_generation_step": MAX_GENERATION_STEP,
                "suppress_known_calls": True,
                "generate_on_reuse": True,
                "revalidate_reset": True,
            }
            baseline = FrozenReplay(ordered, capacity, window_s, **common).run(NoSpeculation())
            verify_baseline(baseline, ordered, service)
            verify_fixed_work(baseline, ordered)
            validate(baseline, ordered, capacity, window_s, workers)
            runs["no_speculation"].append(baseline["metrics"])
            completed = {}
            for label, (draft, eligible) in configurations.items():
                cache_key = (draft, frozenset(eligible))
                if cache_key not in completed:
                    replay = FrozenReplay(
                        ordered,
                        capacity,
                        window_s,
                        **common,
                        generation_provider=draft,
                        speculative_duration_s=expected_search,
                        step0_generation=True,
                        pre_gate=True,
                        requested_width=2,
                    ).run(QuotaGuard(), generation_windows=eligible)
                    verify_fixed_work(replay, ordered)
                    validate(replay, ordered, capacity, window_s, workers)
                    completed[cache_key] = replay["metrics"]
                runs.setdefault(label, []).append(completed[cache_key])
        means = {
            arm: {metric: statistics.mean(row[metric] for row in rows) for metric in METRICS}
            for arm, rows in runs.items()
        }
        for arm, expected in (("standard", REFERENCE), ("no_speculation", "no_speculation")):
            for metric in METRICS:
                if abs(means[arm][metric] - reference[setting][expected][metric]) > 1e-9:
                    raise ValueError(
                        f"{size}/{setting}/{arm}/{metric} differs from the audited replay"
                    )
        results[setting] = {
            "means": means,
            "paired_time_delta_vs_standard_s": {
                arm: [
                    run["mean_completion_s"] - standard_run["mean_completion_s"]
                    for run, standard_run in zip(rows, runs["standard"], strict=True)
                ]
                for arm, rows in runs.items()
            },
        }
        print(f"Validated {size} questions: {setting}", flush=True)
    return {"coverage": coverage, "actor_cost_usd": actor_cost, "settings": results}


def aggregate(cohorts):
    rows_by_arm = {}
    task_count = sum(cohorts)
    for arm in ("no_speculation", *RULES):
        by_cohort = {}
        for size, cohort in cohorts.items():
            rows = [setting["means"][arm] for setting in cohort["settings"].values()]
            by_cohort[size] = {
                "mean_completion_s": statistics.mean(r["mean_completion_s"] for r in rows),
                "mean_draft_cost_usd": statistics.mean(r["draft_cost_usd"] for r in rows),
                "model_cost_usd": cohort["actor_cost_usd"]
                + statistics.mean(r["draft_cost_usd"] for r in rows),
            }
        rows_by_arm[arm] = {
            "by_cohort": by_cohort,
            "mean_completion_s": sum(
                size * row["mean_completion_s"] for size, row in by_cohort.items()
            )
            / task_count,
            "model_cost_usd": sum(row["model_cost_usd"] for row in by_cohort.values()),
            "draft_cost_usd": sum(row["mean_draft_cost_usd"] for row in by_cohort.values()),
        }
    return rows_by_arm


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cohorts = {size: compare_cohort(size, dataset, bank) for size, dataset, bank in COHORTS}
    write_json(
        args.output,
        {
            "rules": RULES,
            "policy": "QuotaGuard",
            "seeds": list(SEEDS),
            "cohorts": cohorts,
            "pooled": aggregate(cohorts),
        },
    )
