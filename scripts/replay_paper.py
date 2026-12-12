"""Recompute the final model pair's non-forecast results from public timing inputs."""

import argparse
import json
import random
from pathlib import Path
from statistics import mean, median

from compare_instant_tools import DURATION, check, run_qa
from paper_inputs import ROOT, cohort, read_input
from replay_admission_policies import BASELINES, SEEDS, SETTINGS
from replay_poster_retail import configure, load_traces
from replay_same_actor_paths import draft_window_coverage, make_provider

from quota_spec.benchmark import run_batches
from quota_spec.ecommerce import SEEDS as RETAIL_SEEDS


def qa_arms(bank, seed, ablate):
    """Only the original orders compare prompts. Only Direct varies the precheck."""
    for name in BASELINES:
        if name == "no_speculation":
            yield name, None, True
            continue
        for method in bank if seed in SEEDS else ("direct_w2",):
            yield name, method, True
            if ablate and seed in SEEDS and method == "direct_w2":
                yield name, method, False


def qa_rows(n, orders, sensitivity):
    tapes, bank = cohort(n)
    windows, coverage = draft_window_coverage(tapes, bank, tuple(bank))
    if coverage["excluded_windows"]:
        raise ValueError("Incomplete draft bank")
    fallback = median(
        s["tool_duration_s"] for t in tapes for s in t["steps"] if s["tool"] == "search"
    )
    providers = {k: make_provider(v) for k, v in bank.items()}
    for setting in SETTINGS:
        tight = setting[0] == "tight_4_workers"
        for seed in range(SEEDS[0], SEEDS[0] + (orders if tight else len(SEEDS))):
            ordered = list(tapes)
            random.Random(seed).shuffle(ordered)
            for name, method, gate in qa_arms(bank, seed, sensitivity and tight):
                m = run_qa(
                    ordered,
                    setting,
                    BASELINES[name],
                    providers.get(method),
                    windows,
                    fallback,
                    pre_gate=gate,
                )
                times = m["per_agent_completion_s"]
                finished = [times[t["task_id"]] for t in tapes if not t["forced_finish"]]
                yield dict(
                    n=n,
                    setting=setting[0],
                    seed=seed,
                    policy=name,
                    method=method,
                    precheck=gate,
                    mean_s=m[DURATION],
                    p95_s=m["p95_completion_s"],
                    batch_s=m["answer_makespan_s"],
                    unforced_s=mean(finished),
                    unforced_n=len(finished),
                    wait_s=m["mean_required_wait_s"],
                    drafts=m["draft_calls"],
                    draft_usd=m["draft_cost_usd"],
                    hits=m["cache_hits"],
                    unused=m["unused_speculative_calls"],
                )


def retail_rows(costs):
    tasks = load_traces(ROOT / "retail.json")
    bills = {(tid, i): cost for tid, i, cost in costs["retail_drafts"]}
    if len(bills) != len(costs["retail_drafts"]):
        raise ValueError("Duplicate Retail draft charge")
    for seconds in (0.25, 2, 3):
        for capacity in (4, 8, 12):
            profile = ("retail", 4, capacity, 5, "burst", None)
            for name, policy in BASELINES.items():
                inputs = configure(tasks, seconds, speculate=name != "no_speculation")
                for seed in RETAIL_SEEDS:
                    events = []
                    m = run_batches(
                        inputs,
                        profile,
                        seed,
                        policy(),
                        seconds,
                        nonblocking=True,
                        pre_gate=True,
                        draft_events=events,
                    )
                    keys = [(e["task_id"], e["step"]) for e in events]
                    if len(keys) != len(set(keys)):
                        raise ValueError("Duplicate draft start")
                    yield dict(
                        setting=f"{seconds}s_{capacity}",
                        seed=seed,
                        policy=name,
                        mean_s=m[DURATION],
                        drafts=len(keys),
                        draft_usd=sum(bills[k] for k in keys),
                    )


def summarize(qa, retail, costs):
    # Each path gets equal weight. Never weight the 32 twice for having two prompts.
    original = [r for r in qa if r["seed"] in SEEDS and r["precheck"]]
    summary = {}
    for policy in BASELINES:
        groups = [[r for r in original if r["n"] == n and r["policy"] == policy] for n in (80, 32)]

        def pooled(field="mean_s", prefix=""):
            counts = [g[0]["unforced_n" if field == "unforced_s" else "n"] for g in groups]
            return sum(
                n * mean(r[field] for r in g if r["setting"].startswith(prefix))
                for n, g in zip(counts, groups)
            ) / sum(counts)

        rows = [r for r in retail if r["policy"] == policy]
        summary[policy] = dict(
            qa_s=pooled(),
            qa_recorded_s=pooled(prefix=("native", "tight")),
            qa_unforced_s=pooled("unforced_s"),
            qa_usd=sum(
                costs["actor_usd"][str(g[0]["n"])] + mean(r["draft_usd"] for r in g) for g in groups
            ),
            retail_s=mean(r["mean_s"] for r in rows),
            retail_usd=costs["actor_usd"]["retail"] + mean(r["draft_usd"] for r in rows),
        )
    return summary


def verify(summary):
    expected = read_input("reference.json")
    corrected = read_input("summary.json")
    for name, row in summary.items():
        for field, value in corrected[name].items():
            check(row[field], value)
        qa = expected["hotpotqa_112_time_cost"][name]
        check(row["qa_s"], qa["mean_time_s"])
        check(row["qa_usd"], qa["model_cost_usd"])
        # Two adaptive guards had missing wait feedback in the archived Retail run.
        if name not in ("quota_guard", "slack_guard"):
            check(row["retail_s"], mean(c[name][DURATION] for c in expected["retail"].values()))
            check(
                row["retail_usd"],
                expected["retail_summary"]["actor_bill_usd"]
                + mean(c[name]["draft_cost_usd"] for c in expected["retail"].values()),
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sensitivity",
        action="store_true",
        help="50 tight-quota orders and a separate precheck ablation",
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    costs = read_input("costs.json")
    qa = [r for n in (80, 32) for r in qa_rows(n, 50 if args.sensitivity else 5, args.sensitivity)]
    retail = list(retail_rows(costs))
    summary = summarize(qa, retail, costs)
    verify(summary)
    print(json.dumps(summary, indent=2))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x") as stream:
            json.dump(
                dict(summary=summary, hotpotqa=qa, retail=retail), stream, indent=2, allow_nan=False
            )
            stream.write("\n")


if __name__ == "__main__":
    main()
