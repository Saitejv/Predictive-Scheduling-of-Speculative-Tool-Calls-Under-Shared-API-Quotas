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

from quota_spec.admission import AdmissionConfig, PredictiveAdmission
from quota_spec.artifacts import source_hashes, write_json
from quota_spec.forecast_study import validate
from quota_spec.frozen_replay import FrozenReplay, load_dataset, scheduling_options
from quota_spec.matched_context_study import CalibratedBank
from quota_spec.policies import (
    CurrentCapacity,
    FixedReserve,
    NoSpeculation,
    QuotaGuard,
    SlackGuard,
    UsageForecastReserve,
)
from quota_spec.probability_calibration import ProbabilityCalibration
from quota_spec.tape_forecasts import TapeBankPredictor, TapeHistory

SETTINGS = (
    ("native_8_workers", 8, 12, 3, None),
    ("native_4_workers", 4, 12, 3, None),
    ("tight_4_workers", 4, 6, 4, None),
    ("slow_4_workers", 4, 8, 5, 3.0),
    ("slow_8_workers", 8, 12, 3, 3.0),
)
SEEDS = (248, 249, 250, 251, 252)
MAX_GENERATION_STEP = 4
DIRECT_BANK = "direct_w2"
TARGETED_BANK = "targeted_w1_high"
HISTORY_BANKS = ("question_only_w2", "full_history_w2")
THOUGHT_BANKS = ("direct_w2", "direct_thought_w2")
FORECAST_LABELS = (
    "history_full",
    "jev_full",
    "jev_own",
    "calibrated_jev_full",
    "calibrated_jev_own",
)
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
        row = by_key[tid, target_step]
        qs = [q for q in row["queries"] if q not in seen][:width]
        return {"queries": qs, "latency_s": row["latency_s"], "cost_usd": row["cost_usd"]}

    return provider


def draft_window_coverage(tapes, bank, bank_names=(DIRECT_BANK, TARGETED_BANK)):
    eligible = {(tape["task_id"], 1) for tape in tapes}
    eligible.update(
        (tape["task_id"], index + 2)
        for tape in tapes
        for index, step in enumerate(tape["steps"][:-1][:MAX_GENERATION_STEP])
        if step["tool"] == "search"
    )
    recorded = {}
    for name in bank_names:
        keys = {(row["task_id"], row["target_step"]) for row in bank[name]}
        if len(keys) != len(bank[name]):
            raise ValueError(f"Duplicate draft window in {name}")
        recorded[name] = eligible & keys
    shared = set.intersection(*recorded.values())
    coverage = {
        "eligible_windows": len(eligible),
        "recorded_windows_by_bank": {name: len(keys) for name, keys in recorded.items()},
        "shared_windows": len(shared),
        "excluded_windows": [
            {"task_id": task_id, "target_step": step} for task_id, step in sorted(eligible - shared)
        ],
    }
    return {(task_id, step - 1) for task_id, step in shared}, coverage


def study(
    dataset_path,
    draft_bank_path,
    output,
    *,
    split="eval",
    include_two_stage=True,
    allow_incomplete_draft_bank=False,
    compare_full_history=False,
    compare_thought=False,
    forecast_bank=None,
    history_dataset=None,
    calibration_path=None,
    pre_gate_all=False,
):
    tapes = load_dataset(dataset_path)["tapes"]
    selected = tapes[20:] if split == "eval" else tapes
    bank = json.loads(Path(draft_bank_path).read_text())
    matched_banks = (
        THOUGHT_BANKS if compare_thought else HISTORY_BANKS if compare_full_history else None
    )
    bank_names = matched_banks or (DIRECT_BANK, TARGETED_BANK)
    generation_windows, coverage = draft_window_coverage(selected, bank, bank_names)
    if coverage["excluded_windows"]:
        message = (
            f"Both draft banks cover {coverage['shared_windows']} of "
            f"{coverage['eligible_windows']} eligible windows"
        )
        if not generation_windows or not allow_incomplete_draft_bank:
            raise ValueError(f"{message}. Supply complete banks or opt into shared-window replay.")
        print(f"{message}. Replaying only those shared windows.", flush=True)
    search_durs = [
        s["tool_duration_s"] for t in selected for s in t["steps"] if s["tool"] == "search"
    ]
    median_search_s = statistics.median(search_durs)

    arms = [("no_speculation", None, NoSpeculation, False, False, 1)]
    if (
        include_two_stage
        and not matched_banks
        and any(s.get("window") is not None for t in selected for s in t["steps"])
    ):
        arms.extend(
            [
                ("2stage_current_capacity", None, CurrentCapacity, False, False, 3),
                ("2stage_quota_guard", None, QuotaGuard, False, False, 3),
                ("2stage_slack_guard", None, SlackGuard, False, False, 3),
            ]
        )
    methods = (
        [(name, name, 2) for name in matched_banks]
        if matched_banks
        else [("direct_w2", DIRECT_BANK, 2), ("targeted_w1", TARGETED_BANK, 1)]
    )
    policies = [
        ("current_capacity", CurrentCapacity, False),
        ("fixed_reserve", FixedReserve, False),
        ("usage_reserve", UsageForecastReserve, False),
        ("quota_guard", QuotaGuard, True),
        ("slack_guard", SlackGuard, True),
    ]
    forecast_options = (forecast_bank, history_dataset, calibration_path)
    if any(forecast_options) and not all(forecast_options):
        raise ValueError("Forecast runs need a bank, history dataset and calibration")
    forecast_predictors = {}
    if all(forecast_options):
        calibration = ProbabilityCalibration(json.loads(calibration_path.read_text()))
        dev_ids = set(calibration.artifact["development_ids"])
        history = TapeHistory(
            [t for t in load_dataset(history_dataset)["tapes"] if t["task_id"] in dev_ids]
        )
        if set(history.training_ids) != dev_ids or dev_ids.intersection(
            t["task_id"] for t in selected
        ):
            raise ValueError(
                "Forecast development and evaluation tasks must be complete and disjoint"
            )
        bank_config = json.loads(forecast_bank.read_text())["config"]
        if (bank_config["model"], bank_config["mode"]) != (
            calibration.artifact["model"],
            calibration.artifact["context"],
        ):
            raise ValueError("Forecast bank model and context must match the calibration")
        raw = TapeBankPredictor(history, forecast_bank)
        calibrated = CalibratedBank(history, forecast_bank, calibration)
        calibrated.measured_overhead = False
        forecast_predictors = dict(
            zip(FORECAST_LABELS, (history, raw, raw, calibrated, calibrated), strict=True)
        )

    def forecast_arm(label, predictor, seed):
        return PredictiveAdmission(
            predictor,
            AdmissionConfig(samples=16, seed=seed, nonblocking=True),
            own_only=label.endswith("_own"),
        )

    metrics_to_report = METRICS + (("forecast_cost_usd",) if forecast_predictors else ())
    arms.extend(
        (f"{method}_{label}", bank_name, policy, True, gate, width)
        for method, bank_name, width in methods
        for label, policy, gate in policies
    )
    arms.extend(
        (f"{method}_{label}", bank_name, label, True, False, width)
        for method, bank_name, width in methods
        for label in forecast_predictors
    )

    opts_base = {
        "max_candidate_age": 7,
        "max_generation_step": MAX_GENERATION_STEP,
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
                    predictor = forecast_predictors[pfac] if isinstance(pfac, str) else None
                    policy = forecast_arm(pfac, predictor, seed) if predictor else pfac()
                    prior_cost = getattr(predictor, "logical_cost_usd", 0)
                    prior_unknown = getattr(predictor, "unknown_cost_calls", 0)
                    kw = dict(opts_base)
                    if bank_key is not None:
                        kw.update(
                            generation_provider=make_provider(bank[bank_key]),
                            speculative_duration_s=median_search_s if service is None else service,
                            step0_generation=step0,
                            pre_gate=pre_gate_all or gate,
                            requested_width=rw,
                        )
                    replay = FrozenReplay(
                        ordered,
                        capacity,
                        window_s,
                        max_active_agents=workers,
                        tool_duration_s=service,
                        **kw,
                    ).run(policy, generation_windows=generation_windows if bank_key else None)
                    validate(replay, ordered, capacity, window_s, workers)
                    verify_fixed_work(replay, ordered)
                    metrics = replay["metrics"]
                    if forecast_predictors:
                        if getattr(predictor, "unknown_cost_calls", 0) != prior_unknown:
                            raise ValueError("A Jev forecast is missing its provider cost")
                        metrics["forecast_cost_usd"] = (
                            getattr(predictor, "logical_cost_usd", 0) - prior_cost
                        )
                    row = {k: metrics[k] for k in metrics_to_report}
                    rows_by_arm[arm_name].append(row)
                    all_rows.append({"setting": sname, "seed": seed, "arm": arm_name, **row})
            means = {}
            paired = {}
            ns_runs = rows_by_arm["no_speculation"]
            for arm_name, runs in rows_by_arm.items():
                means[arm_name] = {
                    k: statistics.mean(r[k] for r in runs) for k in metrics_to_report
                }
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
            "pre_gate_all": pre_gate_all,
            "draft_bank_coverage": coverage,
            "source_sha256": source_hashes(),
            "settings": summaries,
        },
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dataset", type=Path)
    p.add_argument("--draft-bank", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--forecast-bank", type=Path)
    p.add_argument("--history-dataset", type=Path)
    p.add_argument("--calibration", type=Path)
    p.add_argument("--pre-gate-all", action="store_true")
    p.add_argument("--split", choices=("eval", "all"), default="eval")
    p.add_argument("--no-two-stage", action="store_true")
    comparisons = p.add_mutually_exclusive_group()
    comparisons.add_argument("--compare-full-history", action="store_true")
    comparisons.add_argument("--compare-thought", action="store_true")
    p.add_argument(
        "--allow-incomplete-draft-bank",
        action="store_true",
        help="Compare recorded drafts only where both banks cover the same window",
    )
    a = p.parse_args()
    study(
        a.dataset,
        a.draft_bank,
        a.output,
        split=a.split,
        include_two_stage=not a.no_two_stage,
        allow_incomplete_draft_bank=a.allow_incomplete_draft_bank,
        compare_full_history=a.compare_full_history,
        compare_thought=a.compare_thought,
        forecast_bank=a.forecast_bank,
        history_dataset=a.history_dataset,
        calibration_path=a.calibration,
        pre_gate_all=a.pre_gate_all,
    )
