"""Paired, offline QA scheduling ablations using observed search histories."""

import argparse
import asyncio
import json
import math
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path
from statistics import median

from .admission import AdmissionConfig, PredictiveAdmission
from .collect_qa import write_json
from .experiments import batches, bootstrap_ci, source_hashes, summarize
from .fidelity import controlled_tasks
from .forecast_bank import BankPredictor
from .models import Call, load_tasks
from .policies import FixedReserve, NoSpeculation
from .prediction import HistoryPredictor
from .replay import Replay, offline_reference, percentile
from .search import QA_CANDIDATE_GENERATORS, SearchCorpus, qa_candidate_query, sha256_json, tokens
from .workload import dump_tasks

SEEDS = (7, 17, 27, 37, 47)
# Predeclared profiles. Each uses the same deadline budget.
PROFILES = (
    ("single_agent", 1, 3, 0.4, "burst", None),
    ("base", 4, 3, 0.4, "burst", None),
    ("four_agent_staggered", 4, 3, 0.4, "staggered", None),
    ("eight_agent_burst", 8, 3, 0.4, "burst", None),
    ("slow_refill", 4, 3, 1.2, "burst", None),
    ("slower_tool_sensitivity", 4, 3, 0.4, "burst", 0.08),
)
DEADLINE_S = 1.6
METRICS = (
    "mean_completion_s",
    "p95_completion_s",
    "mean_required_wait_s",
    "p95_required_wait_s",
    "deadline_misses",
    "unused_speculative_calls",
    "used_speculations",
    "modeled_decision_overhead_s",
    "stale_decisions",
)


def read_traces(data):
    manifest = json.loads((data / "manifest.json").read_text())
    corpus = SearchCorpus.load(data / "corpus.json")
    if manifest.get("corpus_sha256") != corpus.digest:
        raise ValueError("Manifest does not match corpus")
    if manifest.get("candidate_generator") != "observed-top-title-v1":
        raise ValueError("Benchmark requires QA traces collected with the legacy guesser")
    splits = {}
    for split in ("development", "evaluation"):
        name = f"{split}.json"
        raw = json.loads((data / name).read_text())
        if manifest.get("artifacts", {}).get(name) != sha256_json(raw):
            raise ValueError(f"Manifest does not match {name}")
        tasks = load_tasks(raw)
        if not tasks or len({t.task_id for t in tasks}) != len(tasks):
            raise ValueError(f"{split} needs nonempty, unique QA traces")
        splits[split] = tasks
    if {t.task_id for t in splits["development"]} & {t.task_id for t in splits["evaluation"]}:
        raise ValueError("Development and evaluation tasks overlap")
    max_calls = manifest["collection"]["max_calls"]
    return corpus, splits, max_calls, manifest["agent"]


def strip_candidates(task):
    return replace(
        task,
        steps=tuple(
            replace(
                step,
                think_s=max(0.0, step.think_s - step.candidate_delay_s),
                candidate=None,
                candidate_duration_s=0.0,
                candidate_delay_s=0.0,
            )
            for step in task.steps
        ),
        final_think_s=max(0.0, task.final_think_s - task.final_candidate_delay_s),
        final_candidate=None,
        final_candidate_duration_s=0.0,
        final_candidate_delay_s=0.0,
    )


async def rank_candidates(tasks, corpus, max_calls, generator="ranked"):
    """Rebuild just the optional calls, fetching each past required result in order."""
    ranked = []
    for task in tasks:
        history = []
        clean = strip_candidates(task)

        async def proposal(index, required=None, duration_s=0.0):
            if index >= max_calls:
                return None, 0.0, 0.0
            started = time.perf_counter()
            query = qa_candidate_query(task.task_context, history, generator)
            candidate = Call.search(query) if query else None
            delay = time.perf_counter() - started
            if not candidate:
                return None, 0.0, delay
            if candidate == required:
                return candidate, duration_s, delay
            started = time.perf_counter()
            await asyncio.to_thread(corpus.search, query)
            return candidate, time.perf_counter() - started, delay

        steps = []
        for index, step in enumerate(clean.steps):
            candidate, duration, delay = await proposal(index, step.required, step.duration_s)
            steps.append(
                replace(
                    step,
                    think_s=step.think_s + delay,
                    candidate=candidate,
                    candidate_duration_s=duration,
                    candidate_delay_s=delay,
                )
            )
            query = json.loads(step.required.arguments_json)["query"]
            history.append({"query": query, "results": corpus.search(query)})
        candidate, duration, delay = await proposal(len(steps))
        ranked.append(
            replace(
                clean,
                steps=tuple(steps),
                final_think_s=clean.final_think_s + delay,
                final_candidate=candidate,
                final_candidate_duration_s=duration,
                final_candidate_delay_s=delay,
            )
        )
    return tuple(ranked)


def guess_metrics(tasks):
    counts = Counter(
        pre_search_steps=0,
        guesses=0,
        exact_matches=0,
        new_required_searches=0,
        new_exact_matches=0,
        repeated_required_searches=0,
        repeated_bm25_queries=0,
        prompt_placeholder_searches=0,
        terminal_guesses=0,
        first_step_exact_matches=0,
        later_step_new_exact_matches=0,
    )
    leads, cost = [], []
    placeholder = Call.search("exact search query")
    for task in tasks:
        seen = set()
        seen_terms = set()
        counts["terminal_guesses"] += task.final_candidate is not None
        for index, step in enumerate(task.steps):
            counts["pre_search_steps"] += 1
            counts["guesses"] += step.candidate is not None
            exact = step.candidate == step.required
            new = step.required not in seen
            counts["exact_matches"] += exact
            counts["new_required_searches"] += new
            counts["new_exact_matches"] += new and exact
            counts["first_step_exact_matches"] += index == 0 and exact
            counts["later_step_new_exact_matches"] += index > 0 and new and exact
            counts["repeated_required_searches"] += not new
            terms = frozenset(tokens(json.loads(step.required.arguments_json)["query"]))
            counts["repeated_bm25_queries"] += terms in seen_terms
            seen_terms.add(terms)
            counts["prompt_placeholder_searches"] += step.required == placeholder
            cost.append(step.candidate_delay_s)
            if new and exact:
                leads.append(max(0.0, step.think_s - step.candidate_delay_s))
            seen.add(step.required)
    return {
        **counts,
        "proposal_coverage": counts["guesses"] / counts["pre_search_steps"]
        if counts["pre_search_steps"]
        else None,
        "median_generation_s": median(cost) if cost else None,
        "median_lead_s_for_new_matches": median(leads) if leads else None,
    }


def study_groups(tasks, profile, seed):
    _, agents, _, window, arrival, service = profile
    if service is not None:
        tasks = controlled_tasks(tasks, service)
    for group in batches(tasks, agents, seed, arrival, window):
        yield tuple(replace(t, deadline_s=t.arrival_s + DEADLINE_S) for t in group)


def run_batches(
    tasks,
    profile,
    seed,
    policy,
    service_estimate,
    *,
    nonblocking=False,
    timed=None,
    future_informed=False,
    submitted_together=False,
    pre_gate=False,
    legacy_guard_feedback=False,
    draft_events=None,
):
    _, _, capacity, window, _, service = profile
    results = []
    for group in study_groups(tasks, profile, seed):
        # Each group gets a fresh quota epoch. Reset only the adaptive guards,
        # leaving forecast banks and cumulative billing counters shared.
        if not legacy_guard_feedback and hasattr(policy, "reset_feedback"):
            policy.reset_feedback()
        replay = Replay(
            group,
            capacity,
            window,
            expected_duration_s=service_estimate if service is None else service,
            nonblocking_admission=nonblocking,
            submitted_together=submitted_together,
        )
        results.append(
            offline_reference(replay)
            if future_informed
            else replay.run(policy, pre_gate=pre_gate, legacy_guard_feedback=legacy_guard_feedback)
        )
    for result in results:
        dispatches = Counter(
            e["window_index"] for e in result.events if e["event"] == "call_started"
        )
        if max(dispatches.values(), default=0) > capacity:
            raise AssertionError("Replay exceeded the dispatch quota")
    if timed is not None:
        timed.extend(
            e["decision_wall_s"]
            for result in results
            for e in result.events
            if "decision_wall_s" in e
        )
    if draft_events is not None:
        draft_events.extend(
            e for result in results for e in result.events if e["event"] == "draft_started"
        )
    row = summarize(results)
    decision_events = [
        e for result in results for e in result.events if e["event"] == "candidate_decided"
    ]
    row.update(
        used_speculations=row["speculative_calls"] - row["unused_speculative_calls"],
        eligible_decisions=sum(e["eligible"] for e in decision_events),
        stale_decisions=sum(e["stale"] for e in decision_events),
        skipped_candidates=sum(
            e["event"] == "candidate_skipped" for result in results for e in result.events
        ),
        quota_valid=True,
    )
    return row


def qa_accuracy(data, tasks):
    path = data / "qa_outcomes.json"
    if not path.is_file():
        return None
    by_id = {row["task_id"]: row for row in json.loads(path.read_text())}
    if any(t.task_id not in by_id for t in tasks):
        raise ValueError("QA outcomes do not cover the evaluation split")
    return {
        key: sum(by_id[t.task_id][key] for t in tasks) / len(tasks)
        if all(by_id[t.task_id][key] is not None for t in tasks)
        else None
        for key in ("exact_match", "f1")
    }


def qa_action_metrics(data, tasks):
    ids = {t.task_id for t in tasks}
    with (data / "inference.jsonl").open() as stream:
        records = [r for line in stream if (r := json.loads(line))["task_id"] in ids]
    if not records or {r["task_id"] for r in records} != ids:
        raise ValueError("QA inference records do not cover the evaluation split")
    attempts = [r for r in records if r.get("action_turn") and not r.get("action_retry")]
    return {
        "requests": len(records),
        "first_action_attempts": len(attempts) if "action_turn" in records[0] else None,
        "first_action_attempts_valid": (
            sum(r["failure"] is None for r in attempts) if "action_turn" in records[0] else None
        ),
        "action_retries": sum(bool(r.get("action_retry")) for r in records),
        "terminal_recoveries": sum(bool(r.get("format_recovery")) for r in records),
        "exhausted_query_menus": sum(bool(r.get("menu_exhausted")) for r in records),
        "action_issues": dict(Counter(issue for r in records if (issue := r.get("action_issue")))),
        "searches": guess_metrics(tasks),
        "answer_scores": qa_accuracy(data, tasks),
    }


def compare_qa(data, tasks, corpus_digest, baseline):
    other_corpus, other_splits, _, _ = read_traces(baseline)
    other_tasks = other_splits["evaluation"]
    inputs = {t.task_id: t.task_context for t in tasks}
    if other_corpus.digest != corpus_digest or inputs != {
        t.task_id: t.task_context for t in other_tasks
    }:
        raise ValueError("Paired QA comparison requires identical held-out tasks and corpus")
    configs = [json.loads((p / "collection_config.json").read_text()) for p in (data, baseline)]
    for field in (
        "backend",
        "model",
        "model_revision",
        "max_calls",
        "final_format",
        "recover_actions",
        "max_output_tokens",
        "token_parameter",
    ):
        if configs[0].get(field) != configs[1].get(field):
            raise ValueError(f"Paired QA configuration differs in {field}")
    outcomes = []
    for folder in (data, baseline):
        rows = json.loads((folder / "qa_outcomes.json").read_text())
        outcomes.append({r["task_id"]: r for r in rows})
    current, previous = outcomes
    return {
        "prompt": configs[0]["action_prompt"],
        "baseline_prompt": configs[1]["action_prompt"],
        "paired_tasks": len(tasks),
        "current": qa_action_metrics(data, tasks),
        "baseline": qa_action_metrics(baseline, other_tasks),
        "collection_mean_completion_s": {
            label: sum(rows[tid]["completion_s"] for tid in inputs) / len(tasks)
            for label, rows in (("current", current), ("baseline", previous))
        },
        "answer_differences": {
            key: bootstrap_ci([current[tid][key] - previous[tid][key] for tid in sorted(inputs)])
            for key in ("exact_match", "f1")
            if all(
                current[tid][key] is not None and previous[tid][key] is not None for tid in inputs
            )
        },
    }


async def benchmark(data, output, *, bank_path=None, candidate_variant="ranked", qa_baseline=None):
    if output.exists() and any(output.iterdir()):
        raise ValueError("Benchmark output is not empty; choose a fresh directory")
    corpus, splits, max_calls, agent = read_traces(data)
    qa_comparison = (
        compare_qa(data, splits["evaluation"], corpus.digest, qa_baseline) if qa_baseline else None
    )
    if candidate_variant not in QA_CANDIDATE_GENERATORS[1:]:
        raise ValueError("Choose a candidate variant other than legacy")
    ranked = {
        name: await rank_candidates(tasks, corpus, max_calls, candidate_variant)
        for name, tasks in splits.items()
    }
    development, evaluation = splits["development"], splits["evaluation"]
    timings = [s.duration_s for task in development for s in task.steps]
    service_estimate = sum(timings) / len(timings) if timings else 0.0
    variants = {"legacy": splits, candidate_variant: ranked}
    predictors = {
        name: HistoryPredictor.fit(rows["development"]) for name, rows in variants.items()
    }
    bank = None
    if bank_path:
        bank = BankPredictor(predictors["legacy"], bank_path, evaluation)
        if bank.bank["config"]["development_sha256"] != sha256_json(dump_tasks(development)):
            raise ValueError("Forecast bank does not match development traces")

    base_profile = PROFILES[1]
    timing = {}
    for profile in PROFILES:
        setting, _, _, window, _, _ = profile
        cal = []
        for name, predictor in predictors.items():
            for mode in (False, True):
                cfg = AdmissionConfig(
                    samples=8, horizon_s=window, overhead_s=0, nonblocking_admission=mode
                )
                run_batches(
                    variants[name]["development"],
                    profile,
                    3,
                    PredictiveAdmission(predictor, cfg),
                    service_estimate,
                    nonblocking=mode,
                    timed=cal,
                )
        p95 = percentile(cal, 0.95)
        # Local BM25 calls can take only milliseconds. Preserve sub-ms decision costs.
        timing[setting] = {
            "development_p95_s": p95,
            "charge_s": max(1, math.ceil(p95 * 10_000)) / 10_000,
        }

    # Tune reserve once on the legacy development split and keep it fixed across ablations.
    reserve_scores = {
        reserve: run_batches(
            development,
            base_profile,
            3,
            FixedReserve(reserve),
            service_estimate,
        )["mean_completion_s"]
        for reserve in (0, 1, 2)
    }
    reserve = min(reserve_scores, key=reserve_scores.get)
    clean = tuple(strip_candidates(t) for t in evaluation)
    runs = []
    comparisons = []
    for profile in PROFILES:
        setting, _, capacity, window, _, _ = profile
        overhead_s = timing[setting]["charge_s"]
        paired = {}
        for seed in SEEDS:
            cfg = AdmissionConfig(samples=8, seed=seed, horizon_s=window, overhead_s=overhead_s)
            rows = {
                "no_speculation": run_batches(
                    clean,
                    profile,
                    seed,
                    NoSpeculation(),
                    service_estimate,
                )
            }
            for name, predictor in predictors.items():
                tasks = variants[name]["evaluation"]
                rows[f"{name}_future_informed"] = run_batches(
                    tasks,
                    profile,
                    seed,
                    None,
                    service_estimate,
                    nonblocking=True,
                    future_informed=True,
                )
                for mode in (False, True):
                    suffix = "nonblocking" if mode else "waiting"
                    options = replace(cfg, nonblocking_admission=mode)
                    for policy_name, policy in (
                        ("cross_agent", PredictiveAdmission(predictor, options)),
                        ("own_agent", PredictiveAdmission(predictor, options, own_only=True)),
                        ("fixed_reserve", FixedReserve(min(reserve, capacity - 1))),
                    ):
                        rows[f"{name}_{suffix}_{policy_name}"] = run_batches(
                            tasks,
                            profile,
                            seed,
                            policy,
                            service_estimate,
                            nonblocking=mode,
                        )
            if bank:
                for mode in (False, True):
                    name = f"{bank.name}_{'nonblocking' if mode else 'waiting'}"
                    rows[name] = run_batches(
                        evaluation,
                        profile,
                        seed,
                        PredictiveAdmission(bank, replace(cfg, nonblocking_admission=mode)),
                        service_estimate,
                        nonblocking=mode,
                    )
            for name, row in rows.items():
                paired.setdefault(name, []).append(row)
                runs.append({"profile": setting, "seed": seed, "policy": name, **row})
        contrasts = [(name, "no_speculation") for name in paired if name != "no_speculation"]
        contrasts += [
            (f"{name}_{mode}_cross_agent", f"{name}_{mode}_{baseline}")
            for name in variants
            for mode in ("waiting", "nonblocking")
            for baseline in ("own_agent", "fixed_reserve")
        ]
        contrasts += [
            (f"{candidate_variant}_waiting_cross_agent", "legacy_waiting_cross_agent"),
            ("legacy_nonblocking_cross_agent", "legacy_waiting_cross_agent"),
            (
                f"{candidate_variant}_nonblocking_cross_agent",
                f"{candidate_variant}_waiting_cross_agent",
            ),
            (f"{candidate_variant}_nonblocking_cross_agent", "legacy_nonblocking_cross_agent"),
        ]
        if bank:
            contrasts.append((f"{bank.name}_nonblocking", f"{bank.name}_waiting"))
        for policy, baseline in contrasts:
            pairs = list(zip(paired[policy], paired[baseline], strict=True))
            comparisons.append(
                {
                    "profile": setting,
                    "policy": policy,
                    "baseline": baseline,
                    "metrics": {
                        key: bootstrap_ci([a[key] - b[key] for a, b in pairs]) for key in METRICS
                    },
                }
            )

    summary = {
        "source_agent": agent,
        "task_counts": {name: len(tasks) for name, tasks in splits.items()},
        "corpus_sha256": corpus.digest,
        "trace_sha256": {name: sha256_json(dump_tasks(tasks)) for name, tasks in splits.items()},
        "source_sha256": source_hashes(),
        "seeds": SEEDS,
        "profiles": [
            {
                "name": name,
                "agents": agents,
                "capacity": capacity,
                "window_s": window,
                "arrival": arrival,
                "overridden_service_s": service,
            }
            for name, agents, capacity, window, arrival, service in PROFILES
        ],
        "deadline_since_arrival_s": DEADLINE_S,
        "bootstrap_unit": "paired whole-seed runs over the same evaluation tasks",
        "future_informed_reference": "Greedy, sees future calls and charges no prediction time",
        "reserve": reserve,
        "development_reserve_mean_s": reserve_scores,
        "history_decision_charge_s": timing["base"]["charge_s"],
        "development_p95_history_decision_s": timing["base"]["development_p95_s"],
        "history_decision_timing_by_profile": timing,
        "new_candidate_timing": "Measured locally and saved with the rebuilt traces",
        "forecast_bank_sha256": bank.digest if bank else None,
        "qa_accuracy_shared_frozen_actions": qa_accuracy(data, evaluation),
        "paired_qa": qa_comparison,
        "guess_metrics": {
            name: {split: guess_metrics(rows) for split, rows in all_rows.items()}
            for name, all_rows in variants.items()
        },
    }
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "summary.json", summary)
    write_json(output / "runs.json", runs)
    write_json(output / "comparisons.json", comparisons)
    for name, tasks in ranked.items():
        write_json(output / f"{candidate_variant}-{name}.json", dump_tasks(tasks))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--forecast-bank",
        type=Path,
        help="Optional frozen predictions matching the legacy QA traces",
    )
    parser.add_argument(
        "--candidate-variant", choices=QA_CANDIDATE_GENERATORS[1:], default="ranked"
    )
    parser.add_argument("--qa-baseline", type=Path, help="Other prompt on the same QA tasks")
    args = parser.parse_args()
    try:
        result = asyncio.run(
            benchmark(
                args.data,
                args.output,
                bank_path=args.forecast_bank,
                candidate_variant=args.candidate_variant,
                qa_baseline=args.qa_baseline,
            )
        )
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
    print(
        json.dumps({"output": str(args.output), "guess_metrics": result["guess_metrics"]}, indent=2)
    )


if __name__ == "__main__":
    main()
