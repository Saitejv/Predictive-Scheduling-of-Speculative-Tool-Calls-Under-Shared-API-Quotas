"""Paired resampling and controlled Search duration sweeps on the 80 Direct paths."""

import json
import random
from collections import defaultdict
from statistics import mean, median, quantiles

from compare_instant_tools import DURATION, run_qa
from paper_inputs import cohort
from replay_admission_policies import BASELINES, SEEDS
from replay_same_actor_paths import draft_window_coverage, make_provider


def sample_paths(paths, drafts, rng):
    # Give repeated tasks independent identities and caches, preserving each
    # task's complete action sequence and its corresponding draft bank.
    copies = []
    rows = []
    for i, original in enumerate(rng.choices(paths, k=len(paths))):
        copies.append(dict(original, task_id=str(i)))
        rows.extend(dict(r, task_id=str(i)) for r in drafts[original["task_id"]])
    return copies, rows


def paired(paths, rows, quota, service):
    windows, coverage = draft_window_coverage(paths, {"direct_w2": rows}, ("direct_w2",))
    if coverage["excluded_windows"]:
        raise ValueError("Missing Direct windows")
    fallback = median(
        s["tool_duration_s"] for t in paths for s in t["steps"] if s["tool"] == "search"
    )
    provider = make_provider(rows)
    setting = ("controlled", 4, *quota, service)
    return {
        name: run_qa(
            paths,
            setting,
            BASELINES[name],
            None if name == "no_speculation" else provider,
            windows,
            fallback,
        )[DURATION]
        for name in ("no_speculation", "current_capacity", "usage_reserve")
    }


def main():
    paths, bank = cohort(80)
    drafts = defaultdict(list)
    for r in bank["direct_w2"]:
        drafts[r["task_id"]].append(r)
    sweep = {}
    for quota in ((6, 4), (12, 3)):
        for service in (0.1, 0.25, 0.5, 1, 2, 3, 5):
            runs = []
            for seed in SEEDS:
                order = paths.copy()
                random.Random(seed).shuffle(order)
                runs.append(paired(order, bank["direct_w2"], quota, service))
            sweep[f"{quota[0]}/{quota[1]}s, {service}s"] = {
                k: mean(row[k] for row in runs) for k in runs[0]
            }
    rng = random.Random(585)
    samples = [paired(*sample_paths(paths, drafts, rng), (6, 4), None) for _ in range(200)]
    intervals = {}
    for baseline in ("no_speculation", "current_capacity"):
        savings = [row[baseline] - row["usage_reserve"] for row in samples]
        p = quantiles(savings, n=40, method="inclusive")
        intervals[baseline] = [p[0], p[-1]]
    print(json.dumps({"sweep_s": sweep, "tight_usage_savings_95pct_s": intervals}, indent=2))


if __name__ == "__main__":
    main()
