"""Compare the poster policy with instant-tool references on the frozen poster paths."""

import argparse
import hashlib
import json
import math
import random
from pathlib import Path
from statistics import mean, median

from paper_inputs import ROOT, cohort
from replay_admission_policies import SEEDS, SETTINGS, verify_fixed_work
from replay_poster_retail import configure, load_traces
from replay_same_actor_paths import MAX_GENERATION_STEP, draft_window_coverage, make_provider

from quota_spec.benchmark import run_batches
from quota_spec.forecast_study import validate
from quota_spec.frozen_replay import FrozenReplay, load_dataset, scheduling_options
from quota_spec.policies import NoSpeculation, QuotaGuard, UsageForecastReserve
from quota_spec.upstream import HOTPOT_MAX_STEPS

EVIDENCE = Path("docs/evidence/poster")
HOTPOT_INPUTS = {
    80: (
        Path("results/hotpot-luna-deepseek-pilot/luna-tapes-full"),
        Path("results/hotpot-luna-deepseek-pilot/cohort-80/draft_bank.json"),
    ),
    32: (
        Path("results/unused-luna-32-cohort"),
        Path("results/hotpot-deepseek-draft/cohort-32/draft_bank.json"),
    ),
}
RETAIL_INPUT = Path("results/luna-deepseek-retail-full/deepseek/timing-inputs.json")
DURATION = "mean_completion_s"
ARMS = ("no_speculation", "usage_reserve", "instant_same_quota", "instant_no_quota")


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(value, expected):
    if not math.isclose(value, expected, rel_tol=0, abs_tol=1e-9):
        raise ValueError(f"Expected {expected:.12f}, replayed {value:.12f}")


def run_qa(ordered, setting, policy, provider, windows, median_search, *, pre_gate=True):
    """Run the common fixed-path scheduler and check work and dispatch invariants."""
    _, workers, capacity, window, service = setting
    result = FrozenReplay(
        ordered,
        capacity,
        window,
        max_active_agents=workers,
        tool_duration_s=service,
        max_candidate_age=HOTPOT_MAX_STEPS,
        max_generation_step=MAX_GENERATION_STEP,
        suppress_known_calls=True,
        generate_on_reuse=True,
        revalidate_reset=True,
        **scheduling_options("overlap"),
        generation_provider=provider,
        speculative_duration_s=(median_search if service is None else service)
        if provider
        else None,
        step0_generation=provider is not None,
        pre_gate=pre_gate and provider is not None,
        requested_width=2,
    ).run(policy(), generation_windows=windows if provider else None)
    validate(result, ordered, capacity, window, workers)
    verify_fixed_work(result, ordered)
    return result["metrics"]


def hotpot(count, expected, *, public=False):
    dataset, draft_path = HOTPOT_INPUTS[count]
    tapes, drafts = cohort(count) if public else (load_dataset(dataset)["tapes"], read(draft_path))
    methods = ("direct_w2",) if count == 80 else ("direct_w2", "direct_thought_w2")
    windows, coverage = draft_window_coverage(tapes, drafts, methods)
    if len(tapes) != count or coverage["excluded_windows"]:
        raise ValueError("Poster workload has missing tapes or draft windows")
    providers = {method: make_provider(drafts[method]) for method in methods}
    median_search = median(
        step["tool_duration_s"]
        for tape in tapes
        for step in tape["steps"]
        if step["tool"] == "search"
    )
    instant_tapes = {
        tape["task_id"]: {
            **tape,
            "steps": [{**step, "tool_duration_s": 0.0} for step in tape["steps"]],
        }
        for tape in tapes
    }
    actor_only = mean(sum(step["actor_duration_s"] for step in tape["steps"]) for tape in tapes)
    no_quota_capacity = 1 + sum(
        step["tool"] == "search" for tape in tapes for step in tape["steps"]
    )
    cells = {}
    for setting, workers, capacity, window, service in SETTINGS:
        actual_arms = {"no_speculation": (NoSpeculation, None)}
        for method in methods:
            actual_arms[f"{method}_usage_reserve"] = (UsageForecastReserve, method)
            if count == 80:
                actual_arms[f"{method}_quota_guard"] = (QuotaGuard, method)
        runs = {arm: [] for arm in (*actual_arms, "instant_same_quota", "instant_no_quota")}
        for seed in SEEDS:
            ordered = list(tapes)
            random.Random(seed).shuffle(ordered)
            instant_ordered = [instant_tapes[tape["task_id"]] for tape in ordered]
            for arm, (policy, method) in actual_arms.items():
                metrics = run_qa(
                    ordered,
                    (setting, workers, capacity, window, service),
                    policy,
                    providers.get(method),
                    windows,
                    median_search,
                )
                runs[arm].append(metrics[DURATION])
            for arm, cap in (
                ("instant_same_quota", capacity),
                ("instant_no_quota", no_quota_capacity),
            ):
                result = FrozenReplay(
                    instant_ordered,
                    cap,
                    window,
                    max_active_agents=workers,
                    **scheduling_options("overlap"),
                ).run(NoSpeculation())
                validate(result, instant_ordered, cap, window, workers)
                verify_fixed_work(result, ordered)
                runs[arm].append(result["metrics"][DURATION])
                if arm == "instant_no_quota":
                    check(runs[arm][-1], actor_only)
        means = {arm: mean(values) for arm, values in runs.items()}
        for arm in actual_arms:
            check(means[arm], expected[setting][arm][DURATION])
        means["usage_reserve"] = mean(means[f"{method}_usage_reserve"] for method in methods)
        cells[setting] = {
            "workers": workers,
            "capacity": capacity,
            "window_s": window,
            "search_override_s": service,
            "means_s": means,
            "by_seed_s": runs,
        }
    return {
        "tasks": len(tapes),
        "seeds": SEEDS,
        "settings": cells,
        **(
            {"public_fixture_sha256": digest(ROOT / f"qa-{count}.json")}
            if public
            else {
                "tape_manifest_sha256": digest(dataset / "dataset-manifest.json"),
                "draft_bank_sha256": digest(draft_path),
            }
        ),
    }


def retail(expected, *, public=False):
    path = ROOT / "retail.json" if public else RETAIL_INPUT
    settings = read(EVIDENCE / "modern-model-results.json")["retail"]
    tasks = load_traces(path)
    if len(tasks) != settings["tasks_with_metered_calls"]:
        raise ValueError("Retail trace count differs from the poster")
    actor_only = mean(
        task.final_think_s + sum(step.think_s for step in task.steps) for task in tasks
    )
    no_quota_capacity = 1 + sum(step.quota_required for task in tasks for step in task.steps)
    cells = {}
    for service in settings["service_times_s"]:
        for capacity in settings["quota_choices"]:
            name = f"{service}s_{capacity}"
            runs = {}
            for arm, seconds, cap, policy in (
                ("no_speculation", service, capacity, NoSpeculation),
                ("usage_reserve", service, capacity, UsageForecastReserve),
                ("instant_same_quota", 0.0, capacity, NoSpeculation),
                ("instant_no_quota", 0.0, no_quota_capacity, NoSpeculation),
            ):
                inputs = configure(tasks, seconds, speculate=arm == "usage_reserve")
                profile = (
                    "retail",
                    settings["workers"],
                    cap,
                    settings["quota_window_s"],
                    settings["arrivals"],
                    None,
                )
                runs[arm] = [
                    run_batches(
                        inputs, profile, seed, policy(), seconds, nonblocking=True, pre_gate=True
                    )[DURATION]
                    for seed in settings["seeds"]
                ]
            means = {arm: mean(values) for arm, values in runs.items()}
            for value in runs["instant_no_quota"]:
                check(value, actor_only)
            for arm in ARMS[:2]:
                check(means[arm], expected[name][arm][DURATION])
            cells[name] = {
                "workers": settings["workers"],
                "capacity": capacity,
                "window_s": settings["quota_window_s"],
                "tool_service_s": service,
                "means_s": means,
                "by_seed_s": runs,
            }
    return {
        "tasks": len(tasks),
        "seeds": settings["seeds"],
        "settings": cells,
        "timing_input_sha256": digest(path),
    }


def average(cells, arms=ARMS):
    cells = tuple(cells)
    return {arm: mean(cell["means_s"][arm] for cell in cells) for arm in arms}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--public", action="store_true", help="Use the included timing fixtures")
    args = parser.parse_args()
    poster_figures = (
        ROOT / "reference.json" if args.public else EVIDENCE / "luna-deepseek-poster-figures.json"
    )
    expected = read(poster_figures)
    cohorts = {
        count: hotpot(count, expected[f"hotpotqa_{count}"], public=args.public)
        for count in HOTPOT_INPUTS
    }
    retail_cases = retail(expected["retail"], public=args.public)

    pooled = {}
    for label, prefix in (
        ("all", ""),
        ("recorded_search", ("native", "tight")),
        ("modeled_3s_search", "slow"),
    ):
        means = {
            count: average(
                cell for name, cell in group["settings"].items() if name.startswith(prefix)
            )
            for count, group in cohorts.items()
        }
        pooled[label] = {
            arm: sum(count * row[arm] for count, row in means.items()) / sum(means) for arm in ARMS
        }
    for arm in ARMS[:2]:
        check(pooled["all"][arm], expected["hotpotqa_112_time_cost"][arm]["mean_time_s"])
    cohort_80 = cohorts[80]["settings"]
    recorded_80 = [cohort_80[name] for name, *_, service in SETTINGS if service is None]
    report = {
        "poster_figures_sha256": digest(poster_figures),
        "metric": "Mean seconds from task start to final answer or recorded termination",
        "oracle": "Both instant references set all tool service to zero. The no-quota "
        "reference also removes quota waiting. Recorded actor work and worker counts "
        "are held fixed. Neither reference runs a drafter.",
        "hotpotqa_cohorts": cohorts,
        "retail": retail_cases,
        "summary_s": {
            "hotpotqa_112": pooled,
            "hotpotqa_80_recorded_search": average(recorded_80, (*ARMS, "direct_w2_quota_guard")),
            "retail_15": average(retail_cases["settings"].values()),
        },
    }
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps(report["summary_s"], indent=2))


if __name__ == "__main__":
    main()
