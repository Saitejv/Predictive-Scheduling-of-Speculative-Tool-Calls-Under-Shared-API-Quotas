"""Audit the poster's HotpotQA timing and test candidate selection offline."""

import argparse
import json
import math
import random
import re
import statistics
from pathlib import Path

from replay_admission_policies import verify_fixed_work
from replay_same_actor_paths import (
    MAX_GENERATION_STEP,
    SEEDS,
    SETTINGS,
    THOUGHT_BANKS,
    draft_window_coverage,
    make_provider,
)

from quota_spec.artifacts import write_json
from quota_spec.forecast_study import validate
from quota_spec.frozen_replay import FrozenReplay, load_dataset, scheduling_options
from quota_spec.policies import CurrentCapacity, NoSpeculation, QuotaGuard

METRICS = (
    "mean_completion_s",
    "mean_required_wait_s",
    "draft_calls",
    "draft_cost_usd",
    "speculative_calls",
    "unused_speculative_calls",
    "cache_hits",
    "inflight_hits",
)


def score_rows(tapes, rows):
    by_id = {tape["task_id"]: tape for tape in tapes}
    named_first, named_only, oracle = [], [], []
    counts = dict(
        windows=0,
        next_is_search=0,
        top_one=0,
        top_two=0,
        named_first_top_one=0,
        empty=0,
        top_two_first_turn=0,
        first_turn_windows=0,
        apparent_format_misses=0,
        top_two_next_search=0,
        top_two_any_later_search=0,
    )
    for row in rows:
        tape = by_id[row["task_id"]]
        step = tape["steps"][row["target_step"] - 1]
        target = step["query"] if step["tool"] == "search" else None
        queries = row["queries"]
        question = tape["question"]
        named = [
            title
            for title in queries
            if re.search(rf"(?<!\w){re.escape(title)}(?!\w)", question, re.I)
        ]
        named_first.append({**row, "queries": named + [q for q in queries if q not in named]})
        named_only.append({**row, "queries": named})
        oracle.append({**row, "queries": [target] if target else []})
        counts["windows"] += 1
        counts["next_is_search"] += target is not None
        counts["top_one"] += target in queries[:1]
        counts["top_two"] += target in queries
        counts["named_first_top_one"] += target in named_first[-1]["queries"][:1]
        counts["empty"] += not queries
        later = [
            s["query"] for s in tape["steps"][row["target_step"] - 1 :] if s["tool"] == "search"
        ]
        counts["top_two_next_search"] += bool(set(queries).intersection(later[:1]))
        counts["top_two_any_later_search"] += bool(set(queries).intersection(later))
        if row["target_step"] == 1:
            counts["first_turn_windows"] += 1
            counts["top_two_first_turn"] += target in queries
        if target is not None and target not in queries:
            normalized = " ".join(target.replace("_", " ").casefold().split())
            counts["apparent_format_misses"] += any(
                " ".join(q.replace("_", " ").casefold().split()) == normalized for q in queries
            )
    return named_first, named_only, oracle, counts


def verify_baseline(run, tapes, search_override):
    metrics = run["metrics"]
    for tape in tapes:
        tid = tape["task_id"]
        seconds = sum(
            step["actor_duration_s"]
            + (
                search_override
                if search_override is not None and step["tool"] == "search"
                else step["tool_duration_s"]
            )
            for step in tape["steps"]
        )
        expected = seconds + metrics["per_agent_wait_s"][tid]
        actual = metrics["per_agent_completion_s"][tid]
        if not math.isclose(actual, expected, rel_tol=0, abs_tol=1e-9):
            raise ValueError(f"Baseline elapsed time mismatch on {tid}: {actual} vs {expected}")
    if metrics["search_calls"] != sum(
        step["tool"] == "search" for tape in tapes for step in tape["steps"]
    ):
        raise ValueError("Baseline omitted a recorded search")


def audit(dataset, bank_path, poster_evidence=None):
    tapes = load_dataset(dataset)["tapes"]
    bank = json.loads(Path(bank_path).read_text())
    methods = THOUGHT_BANKS if poster_evidence else ("direct_w2",)
    if poster_evidence:
        poster = json.loads(Path(poster_evidence).read_text())["hotpotqa_drafting"]
        published = {setting["name"]: setting["means"] for setting in poster["settings"]}
    else:
        tapes = tapes[20:]
        published = {}
    windows, coverage = draft_window_coverage(tapes, bank, methods)
    if not windows or (poster_evidence and coverage["excluded_windows"]):
        raise ValueError("The draft banks must cover all eligible windows")
    search_durations = [
        step["tool_duration_s"]
        for tape in tapes
        for step in tape["steps"]
        if step["tool"] == "search"
    ]
    search_median = statistics.median(search_durations)
    variants, ranking = {}, {}
    for method in methods:
        original = [
            row for row in bank[method] if (row["task_id"], row["target_step"] - 1) in windows
        ]
        named, named_only, oracle, ranking[method] = score_rows(tapes, original)
        variants[method] = (
            ("ranked_two", make_provider(original), 2, windows),
            ("ranked_one", make_provider(original), 1, windows),
            ("named_first_two", make_provider(named), 2, windows),
            ("named_only_one", make_provider(named_only), 1, windows),
            (
                "first_turn_only",
                make_provider(original),
                2,
                {key for key in windows if key[1] == 0},
            ),
            ("exact_next_oracle", make_provider(oracle), 2, windows),
        )

    results = {}
    settings = (
        *SETTINGS,
        ("single_agent_no_contention_actual", 1, 100_000, 3, None),
        ("single_agent_no_contention_3s", 1, 100_000, 3, 3.0),
    )
    for name, workers, capacity, window_s, service in settings:
        rows = {}
        for seed in SEEDS:
            ordered = list(tapes)
            random.Random(seed).shuffle(ordered)
            common = {
                "max_active_agents": workers,
                "tool_duration_s": service,
                "max_candidate_age": 7,
                "max_generation_step": MAX_GENERATION_STEP,
                "suppress_known_calls": True,
                "generate_on_reuse": True,
                "revalidate_reset": True,
                **scheduling_options("overlap"),
            }
            baseline = FrozenReplay(ordered, capacity, window_s, **common).run(NoSpeculation())
            verify_baseline(baseline, ordered, service)
            validate(baseline, ordered, capacity, window_s, workers)
            verify_fixed_work(baseline, ordered)
            rows.setdefault("no_speculation", []).append(baseline["metrics"])
            for method, arms in variants.items():
                for policy in (CurrentCapacity, QuotaGuard):
                    policy_name = "current_capacity" if policy is CurrentCapacity else "quota_guard"
                    for arm, provider, width, arm_windows in arms:
                        replay = FrozenReplay(
                            ordered,
                            capacity,
                            window_s,
                            **common,
                            generation_provider=provider,
                            speculative_duration_s=search_median if service is None else service,
                            step0_generation=True,
                            pre_gate=True,
                            requested_width=width,
                        ).run(policy(), generation_windows=arm_windows)
                        validate(replay, ordered, capacity, window_s, workers)
                        verify_fixed_work(replay, ordered)
                        rows.setdefault(f"{method}_{policy_name}_{arm}", []).append(
                            replay["metrics"]
                        )
        means = {
            arm: {metric: statistics.mean(row[metric] for row in runs) for metric in METRICS}
            for arm, runs in rows.items()
        }
        if name in published:
            for arm, values in means.items():
                reference = arm.removesuffix("_ranked_two")
                if reference in published[name]:
                    for metric in METRICS:
                        expected = published[name][reference][metric]
                        if not math.isclose(values[metric], expected, rel_tol=0, abs_tol=1e-9):
                            raise ValueError(f"Poster mismatch for {name}/{reference}/{metric}")
        results[name] = means
        print(f"Checked {len(tapes)} tasks in {name}", flush=True)
    return {
        "coverage": coverage,
        "ranking": ranking,
        "workload": {
            "tasks": len(tapes),
            "total_actor_s": sum(s["actor_duration_s"] for t in tapes for s in t["steps"]),
            "total_search_s": sum(search_durations),
            "median_search_s": search_median,
            "median_direct_draft_s": statistics.median(
                row["latency_s"] for row in bank["direct_w2"]
            ),
        },
        "settings": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default="results/unused-luna-32-cohort")
    parser.add_argument("--bank", default="docs/evidence/poster/hotpotqa-thought-draft-bank.json")
    parser.add_argument(
        "--poster-evidence", default="docs/evidence/poster/admission-with-draft-precheck.json"
    )
    parser.add_argument(
        "--confirm-80",
        action="store_true",
        help="Replay a separate saved Direct bank for 80 questions.",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.confirm_80:
        results = audit(
            "results/quota-win-2026-11-15-replication-cohort", "results/eval_80_draft_bank.json"
        )
    else:
        results = audit(args.dataset, args.bank, args.poster_evidence)
    write_json(args.output, results)
