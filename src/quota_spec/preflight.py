"""Record environment and model access without printing or storing credentials."""

import argparse
import asyncio
import importlib.util
import json
import os
import platform
import shutil
import urllib.request
from pathlib import Path


def probe_providers(data, providers):
    from .configuration import predictor_for
    from .forecast_bank import bank_cases
    from .models import load_tasks
    from .prediction import HistoryPredictor
    from .qa import HTTPQA

    development = load_tasks(json.loads((data / "development.json").read_text()))
    if not development:
        raise ValueError("A development trace is required for provider probes")
    history = HistoryPredictor.fit(development)
    _, observation, agent, _ = next(
        (case for case in bank_cases(development[:1]) if case[0][-1]),
        (None, None, None, None),
    )
    results = {}
    for name in dict.fromkeys(providers):
        client = None
        failure = None
        try:
            if name == "qa":
                client = HTTPQA()
                asyncio.run(client.decide(development[0].task_context, []))
            else:
                if observation is None:
                    raise ValueError("The first development task needs a recorded candidate")
                client = predictor_for(name, history)
                client.predict(observation, agent)
        except (ValueError, OSError) as exc:
            failure = type(exc).__name__
        record = client.records[-1] if client and client.records else {}
        results[name] = {
            "status": "passed" if failure is None else "failed",
            "model": getattr(client, "model", None),
            "model_revision": getattr(client, "model_revision", None),
            "model_returned": record.get("model_returned"),
            "http_status": record.get("http_status"),
            "failure": record.get("failure") or failure,
            **{
                field: record.get(field)
                for field in ("latency_s", "input_tokens", "output_tokens", "cost_usd")
            },
        }
    return results


def inspect(output, *, online=False, probe=(), data=Path("data")):
    output.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(output).free
    model_id = "jaredpalmer/kev-0.8b"
    model = {"id": model_id, "tag": "v1.0", "revision": None}
    try:
        if not online:
            raise RuntimeError("Offline preflight; metadata lookup not requested")
        with urllib.request.urlopen(
            f"https://huggingface.co/api/models/{model_id}/revision/v1.0", timeout=15
        ) as response:
            metadata = json.load(response)
        model.update(revision=metadata["sha"], gated=metadata.get("gated"))
    except Exception as exc:
        model["metadata_failure"] = type(exc).__name__ if online else None
        model["metadata_status"] = "lookup_failed" if online else "not_probed_offline"
    result = {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "disk_free_bytes": free,
        "packages": {
            name: importlib.util.find_spec(name) is not None
            for name in ("fastapi", "uvicorn", "httpx", "torch", "mlx_lm", "transformers")
        },
        "jev": {
            "credential_present": bool(os.environ.get("TYPESAFE_API_KEY")),
            "status": "configured_not_probed"
            if os.environ.get("TYPESAFE_API_KEY")
            else "unavailable_missing_credential",
            "contract": "POST base/v1/systemone (base ending /v1: /systemone; base ending /alpha: /decisions); Bearer auth; state/model/questions; answers.*.noul",
            "inference_latency_s": None,
            "cost_usd": None,
            "source": "https://docs.typesafe.ai/api/system-one",
        },
        "kev": {
            "endpoint_configured": bool(os.environ.get("KEV_BASE_URL")),
            "selected_artifact": model,
            "inference_latency_s": None,
            "cost_usd": None,
            "status": "configured_not_probed"
            if os.environ.get("KEV_BASE_URL")
            else "unavailable_not_installed",
            "reason": None
            if os.environ.get("KEV_BASE_URL")
            else "Set KEV_BASE_URL to a separately configured serving endpoint.",
            "contract": "Same System One endpoint; adapter URL must target a server loaded with the selected pinned artifact",
            "source": "https://github.com/jaredpalmer/kev",
        },
        "speculator": {
            "endpoint_configured": bool(os.environ.get("SPECULATOR_CHAT_URL")),
            "model_configured": bool(os.environ.get("SPECULATOR_MODEL")),
            "credential_present": bool(os.environ.get("SPECULATOR_API_KEY")),
            "status": "configured_not_probed"
            if os.environ.get("SPECULATOR_CHAT_URL") and os.environ.get("SPECULATOR_MODEL")
            else "unavailable_missing_endpoint_or_model",
            "inference_latency_s": None,
            "cost_usd": None,
        },
        "qa": {
            "endpoint_configured": bool(os.environ.get("QA_CHAT_URL")),
            "model_configured": bool(os.environ.get("QA_MODEL")),
            "credential_present": bool(os.environ.get("QA_API_KEY")),
            "status": "configured_not_probed"
            if os.environ.get("QA_CHAT_URL") and os.environ.get("QA_MODEL")
            else "unavailable_missing_endpoint_or_model",
            "inference_latency_s": None,
            "cost_usd": None,
        },
    }
    if probe:
        result["probes"] = probe_providers(data, probe)
    (output / "preflight.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("results/access"))
    parser.add_argument(
        "--online", action="store_true", help="Fetch public model metadata (no inference)"
    )
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--probe",
        nargs="+",
        choices=("qa", "jev", "kev"),
        help="Make one inference request per selected provider using a development task",
    )
    args = parser.parse_args()
    try:
        result = inspect(args.output, online=args.online, probe=args.probe, data=args.data)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if any(row["status"] == "failed" for row in result.get("probes", {}).values()):
        parser.exit(1, "At least one provider probe failed. See preflight.json.\n")


if __name__ == "__main__":
    main()
