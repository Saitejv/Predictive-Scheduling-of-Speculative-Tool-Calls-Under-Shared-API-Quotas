"""Shared environment-driven policy factory for the live gateway and QA harness."""

import json
import os
from pathlib import Path

from .admission import AdmissionConfig, PredictiveAdmission
from .models import load_tasks
from .policies import (
    CurrentCapacity,
    FixedReserve,
    NoSpeculation,
    QuotaGuard,
    SlackGuard,
    UsageForecastReserve,
)
from .prediction import HistoryPredictor
from .refill_reserve import ArrivalReserve, RefillDemand, RefillReserve


def env_float(value, *names, default=None):
    if value is not None:
        return value
    for name in names:
        if raw := os.environ.get(name):
            try:
                return float(raw)
            except ValueError as exc:
                raise ValueError(f"{name} must be a number") from exc
    return default


def predictor_for(name, history, **options):
    from .adapters import JevPredictor, KevPredictor, MockSystemOnePredictor

    constructors = {"jev": JevPredictor, "kev": KevPredictor, "mock": MockSystemOnePredictor}
    if name not in constructors:
        raise ValueError(f"Unknown external predictor: {name}")
    return constructors[name](history, **options)


def study_live_policies(history, frozen, predictors, predictor_options):
    config = AdmissionConfig(**frozen["admission"])
    policies = {
        "no_speculation": NoSpeculation(),
        "current_capacity": CurrentCapacity(),
        "fixed_reserve": FixedReserve(frozen["reserve"]),
        "usage_forecast": UsageForecastReserve(),
        "progress_order": NoSpeculation(),
        "progress_current_capacity": CurrentCapacity(),
        "predictive": PredictiveAdmission(history, config),
        "own_agent_only": PredictiveAdmission(history, config, own_only=True),
    }
    for backend in predictors:
        if backend == "history":
            continue
        for mode in ("full", "own"):
            policies[f"{backend}_{mode}"] = PredictiveAdmission(
                predictor_for(backend, history, context="progress", **predictor_options),
                config,
                own_only=mode == "own",
            )
    return policies


def configured_policy(name=None, *, workers=None):
    name = name or os.environ.get("QUOTA_POLICY", "current_capacity")
    baselines = {
        "no_speculation": NoSpeculation,
        "current_capacity": CurrentCapacity,
        "fixed_reserve": lambda: FixedReserve(int(os.environ.get("QUOTA_RESERVE", "1"))),
        "usage_forecast": UsageForecastReserve,
        "quota_guard": QuotaGuard,
        "slack_guard": SlackGuard,
    }
    if name in baselines:
        return baselines[name]()
    if name not in ("predictive", "own_agent_only", "refill_reserve", "arrival_refill_reserve"):
        raise ValueError(f"Unknown QUOTA_POLICY: {name}")
    tasks = load_tasks(
        json.loads(Path(os.environ.get("QUOTA_HISTORY", "data/development.json")).read_text())
    )
    if name in ("refill_reserve", "arrival_refill_reserve"):
        arrivals = None
        if name == "arrival_refill_reserve":
            arrivals = ArrivalReserve(
                workers
                if workers is not None
                else int(os.environ.get("QUOTA_REFILL_WORKERS", "4")),
                env_float(None, "QUOTA_ARRIVAL_GRACE_WINDOWS", default=0.25),
            )
        spill_limit = 0.0 if arrivals is not None else 0.05
        return RefillReserve(
            RefillDemand.from_tasks(tasks),
            env_float(None, "QUOTA_REFILL_SPILL_LIMIT", default=spill_limit),
            arrivals=arrivals,
        )
    history = HistoryPredictor.fit(tasks)
    predictor_name = os.environ.get("QUOTA_PREDICTOR", "history")
    predictor = history
    if predictor_name != "history":
        predictor = predictor_for(
            predictor_name,
            history,
            context=os.environ.get("QUOTA_CONTEXT", "progress"),
        )
    config = AdmissionConfig(
        samples=int(os.environ.get("QUOTA_SAMPLES", "16")),
        horizon_s=float(os.environ.get("QUOTA_HORIZON_S", "30")),
        max_calls=int(os.environ.get("QUOTA_MAX_CALLS", "4")),
        epsilon=float(os.environ.get("QUOTA_EPSILON", ".05")),
        overhead_s=float(os.environ.get("QUOTA_OVERHEAD_S", ".001")),
    )
    return PredictiveAdmission(predictor, config, own_only=name == "own_agent_only")
