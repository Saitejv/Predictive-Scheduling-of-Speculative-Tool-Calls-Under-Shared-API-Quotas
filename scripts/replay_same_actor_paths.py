"""Controlled same-actor-path replay comparing draft and admission policies.

Holds authoritative actor actions, actor timings, measured Search durations,
question arrival orders, and shared quota fixed while charging recorded draft
latency and cost.
"""

import argparse
import json
import random
import socket
import statistics
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

from replay_admission_policies import verify_fixed_work

from quota_spec.artifacts import source_hashes, write_json
from quota_spec.forecast_study import validate
from quota_spec.frozen_replay import FrozenReplay, load_dataset, scheduling_options
from quota_spec.policies import (
    CurrentCapacity,
    NoSpeculation,
    QuotaGuard,
    SlackGuard,
)

SETTINGS = (
    ("native_8_workers", 8, 12, 3, None),
    ("native_4_workers", 4, 12, 3, None),
    ("tight_4_workers", 4, 6, 4, None),
    ("slow_4_workers", 4, 8, 5, 3.0),
    ("slow_8_workers", 8, 12, 3, 3.0),
)
SEEDS = (248, 249, 250, 251, 252)
METRICS = (
    "mean_completion_s",
    "p95_completion_s",
    "answer_makespan_s",
    "resource_makespan_s",
    "mean_required_wait_s",
    "search_calls",
    "speculative_calls",
    "unused_speculative_calls",
    "cache_hits",
    "inflight_hits",
    "draft_calls",
    "draft_abstained",
    "draft_suppressed_by_gate",
    "draft_cost_usd",
)


def make_provider(rows):
    by_key = {(r["task_id"], r["target_step"]): r for r in rows}

    def provider(state, step, *, context=None):
        tid = context["task_id"]
        target_step = context["target_step"]
        width = context["width"]
        seen = set(context["seen"])
        row = by_key.get((tid, target_step))
        if not row:
            return {"queries": [], "latency_s": 0.0, "cost_usd": 0.0}
        qs = [q for q in row["queries"] if q not in seen][:width]
        return {"queries": qs, "latency_s": row["latency_s"], "cost_usd": row["cost_usd"]}

    return provider


def study(dataset_path, draft_bank_path, output, *, split="eval", include_two_stage=True):
    tapes = load_dataset(dataset_path)["tapes"]
    selected = tapes[20:] if split == "eval" else tapes
    bank = json.loads(Path(draft_bank_path).read_text())
    search_durs = [
        s["tool_duration_s"] for t in selected for s in t["steps"] if s["tool"] == "search"
    ]
    median_search_s = statistics.median(search_durs)

    arms = [("no_speculation", None, NoSpeculation, False, False, 1)]
    if include_two_stage and any(s.get("window") is not None for t in selected for s in t["steps"]):
        arms.extend(
            [
                ("2stage_current_capacity", None, CurrentCapacity, False, False, 3),
                ("2stage_quota_guard", None, QuotaGuard, False, False, 3),
                ("2stage_slack_guard", None, SlackGuard, False, False, 3),
            ]
        )
    arms.extend(
        [
            ("direct_w2_current_capacity", "direct_w2", CurrentCapacity, True, False, 2),
            ("direct_w2_quota_guard", "direct_w2", QuotaGuard, True, True, 2),
            ("direct_w2_slack_guard", "direct_w2", SlackGuard, True, True, 2),
            ("targeted_w1_current_capacity", "targeted_w1_high", CurrentCapacity, True, False, 1),
            ("targeted_w1_quota_guard", "targeted_w1_high", QuotaGuard, True, True, 1),
            ("targeted_w1_slack_guard", "targeted_w1_high", SlackGuard, True, True, 1),
        ]
    )

    opts_base = {
        "max_candidate_age": 7,
        "max_generation_step": 4,
        "suppress_known_calls": True,
        "generate_on_reuse": True,
        "revalidate_reset": True,
        **scheduling_options("overlap"),
    }

    output.mkdir(parents=True, exist_ok=False)
    all_rows, summaries = [], []
    with (
        patch.object(socket.socket, "connect", side_effect=AssertionError("Offline replay")),
        patch.object(socket.socket, "connect_ex", side_effect=AssertionError("Offline replay")),
    ):
        for sname, workers, capacity, window_s, service in SETTINGS:
            rows_by_arm = defaultdict(list)
            for seed in SEEDS:
                ordered = list(selected)
                random.Random(seed).shuffle(ordered)
                for arm_name, bank_key, pfac, step0, gate, rw in arms:
                    kw = dict(opts_base)
                    if bank_key is not None:
                        kw.update(
                            generation_provider=make_provider(bank[bank_key]),
                            speculative_duration_s=median_search_s if service is None else service,
                            step0_generation=step0,
                            pre_gate=gate,
                            requested_width=rw,
                        )
                    replay = FrozenReplay(
                        ordered,
                        capacity,
                        window_s,
                        max_active_agents=workers,
                        tool_duration_s=service,
                        **kw,
                    ).run(pfac())
                    validate(replay, ordered, capacity, window_s, workers)
                    verify_fixed_work(replay, ordered)
                    metrics = replay["metrics"]
                    row = {k: metrics[k] for k in METRICS}
                    rows_by_arm[arm_name].append(row)
                    all_rows.append({"setting": sname, "seed": seed, "arm": arm_name, **row})
            means = {}
            paired = {}
            ns_runs = rows_by_arm["no_speculation"]
            for arm_name, runs in rows_by_arm.items():
                means[arm_name] = {k: statistics.mean(r[k] for r in runs) for k in METRICS}
                diffs = [
                    r["mean_completion_s"] - b["mean_completion_s"]
                    for r, b in zip(runs, ns_runs, strict=True)
                ]
                paired[arm_name] = {
                    "mean_diff_vs_no_spec_s": statistics.mean(diffs),
                    "wins": sum(d < -1e-6 for d in diffs),
                    "ties": sum(abs(d) <= 1e-6 for d in diffs),
                    "losses": sum(d > 1e-6 for d in diffs),
                    "per_seed_diffs_s": diffs,
                }
            summaries.append(
                {
                    "name": sname,
                    "workers": workers,
                    "capacity": capacity,
                    "window_s": window_s,
                    "search_override_s": service,
                    "counterfactual_unmatched_search_s": median_search_s
                    if service is None
                    else service,
                    "means": means,
                    "paired_vs_no_speculation": paired,
                }
            )
            print("Validated", sname, flush=True)
    write_json(output / "runs.json", all_rows)
    write_json(
        output / "summary.json",
        {
            "evaluation_tasks": len(selected),
            "evaluation_ids": [t["task_id"] for t in selected],
            "seeds": SEEDS,
            "split": split,
            "source_sha256": source_hashes(),
            "settings": summaries,
        },
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dataset", type=Path)
    p.add_argument("--draft-bank", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--split", choices=("eval", "all"), default="eval")
    p.add_argument("--no-two-stage", action="store_true")
    a = p.parse_args()
    study(
        a.dataset,
        a.draft_bank,
        a.output,
        split=a.split,
        include_two_stage=not a.no_two_stage,
    )
