"""Compare the live HotpotQA admission policies on a shared frozen workload."""

import argparse
import hashlib
import json
import math
import random
import socket
from collections import defaultdict
from pathlib import Path
from statistics import mean
from unittest.mock import patch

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
BASELINES = {
    "no_speculation": NoSpeculation,
    "current_capacity": CurrentCapacity,
    "fixed_reserve": FixedReserve,
    "usage_reserve": UsageForecastReserve,
    "quota_guard": QuotaGuard,
    "slack_guard": SlackGuard,
}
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
)


def verify_fixed_work(run, tapes):
    actions = defaultdict(list)
    starts = {}
    drafts = set()
    for event in run["events"]:
        if event["event"] == "actor_started":
            starts[event["task_id"], event["step"]] = event["time_s"]
        elif event["event"] == "generation_started":
            drafts.add((event["task_id"], event["step"]))
        elif event["event"] == "required_ready":
            key = event["task_id"], event["step"]
            actions[key[0]].append((event["action"], event["time_s"] - starts.pop(key)))
    assert not starts
    for tape in tapes:
        expected = tape["steps"]
        actual = actions[tape["task_id"]]
        assert len(actual) == len(expected)
        for (action, seconds), step in zip(actual, expected, strict=True):
            assert action == step["action"]
            assert math.isclose(seconds, step["actor_duration_s"], abs_tol=1e-9)
    return drafts


def study(dataset, bank_path, calibration_path, output, *, pre_gate_all=False):
    tapes = load_dataset(dataset)["tapes"]
    dev, evaluation = tapes[:20], tapes[20:]
    history = TapeHistory(dev)
    calibration = ProbabilityCalibration(json.loads(calibration_path.read_text()))
    bank = json.loads(bank_path.read_text())
    assert set(calibration.artifact["development_ids"]) == set(history.training_ids)
    assert calibration.artifact["model"] == bank["config"]["model"]
    assert calibration.artifact["context"] == bank["config"]["mode"]
    dataset_hash = hashlib.sha256((dataset / "dataset-manifest.json").read_bytes()).hexdigest()
    assert bank["config"]["dataset_sha256"] == dataset_hash
    assert bank["config"]["max_candidate_age"] >= 7
    raw = TapeBankPredictor(history, bank_path)
    calibrated = CalibratedBank(history, bank_path, calibration)
    calibrated.measured_overhead = False
    predictors = {
        "history_full": history,
        "jev_full": raw,
        "jev_own": raw,
        "calibrated_jev_full": calibrated,
        "calibrated_jev_own": calibrated,
    }
    output.mkdir(parents=True, exist_ok=False)
    all_rows, summaries = [], []
    with (
        patch.object(socket.socket, "connect", side_effect=AssertionError("Offline replay")),
        patch.object(socket.socket, "connect_ex", side_effect=AssertionError("Offline replay")),
    ):
        for name, workers, capacity, window, service in SETTINGS:
            rows = defaultdict(list)
            for seed in SEEDS:
                ordered = list(evaluation)
                random.Random(seed).shuffle(ordered)
                reference_drafts = None
                for policy_name in (*BASELINES, *predictors):
                    policy = (
                        BASELINES[policy_name]()
                        if policy_name in BASELINES
                        else PredictiveAdmission(
                            predictors[policy_name],
                            AdmissionConfig(samples=16, seed=seed, nonblocking=True),
                            own_only=policy_name.endswith("_own"),
                        )
                    )
                    replay = FrozenReplay(
                        ordered,
                        capacity,
                        window,
                        max_active_agents=workers,
                        tool_duration_s=service,
                        max_candidate_age=7,
                        max_generation_step=4,
                        suppress_known_calls=True,
                        generate_on_reuse=True,
                        revalidate_reset=True,
                        pre_gate=pre_gate_all,
                        **scheduling_options("overlap"),
                    ).run(policy)
                    validate(replay, ordered, capacity, window, workers)
                    drafts = verify_fixed_work(replay, ordered)
                    if policy_name == "no_speculation":
                        assert not drafts
                    elif not pre_gate_all and reference_drafts is None:
                        reference_drafts = drafts
                    elif not pre_gate_all:
                        assert drafts == reference_drafts
                    metrics = replay["metrics"]
                    row = {k: metrics[k] for k in METRICS}
                    rows[policy_name].append(row)
                    all_rows.append({"setting": name, "seed": seed, "policy": policy_name, **row})
            means = {
                policy: {k: mean(row[k] for row in runs) for k in METRICS}
                for policy, runs in rows.items()
            }
            summaries.append(
                {
                    "name": name,
                    "workers": workers,
                    "capacity": capacity,
                    "window_s": window,
                    "search_override_s": service,
                    "means": means,
                }
            )
            print("Validated", name, flush=True)
    write_json(output / "runs.json", all_rows)
    write_json(
        output / "summary.json",
        {
            "development_tasks": len(dev),
            "evaluation_tasks": len(evaluation),
            "evaluation_ids": [t["task_id"] for t in evaluation],
            "seeds": SEEDS,
            "dataset_manifest_sha256": dataset_hash,
            "jev_bank_sha256": bank["sha256"],
            "calibration_sha256": calibration.artifact["sha256"],
            "source_sha256": source_hashes(),
            "pre_gate_all": pre_gate_all,
            "settings": summaries,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--bank", type=Path, required=True)
    parser.add_argument("--calibration", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pre-gate-all", action="store_true")
    args = parser.parse_args()
    study(args.dataset, args.bank, args.calibration, args.output, pre_gate_all=args.pre_gate_all)
