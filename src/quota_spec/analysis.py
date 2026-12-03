"""Export report and poster figures from a frozen study without model access."""

import argparse
import csv
import hashlib
import io
import json
import tarfile
from collections import defaultdict
from pathlib import Path

from .replay import percentile
from .telemetry import inference_by_stage, summarize_inference


def _read(path):
    return json.loads(path.read_text())


def _csv(output, name, fields, rows):
    with (output / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def comparison_rows(study):
    settings = {}
    for row in _read(study / "runs.json"):
        settings[row["setting"]] = {
            key: row[key]
            for key in ("agents", "capacity", "window_s", "arrival", "prediction_error", "tasks")
        }
    for row in _read(study / "metric_comparisons.json"):
        for metric, interval in row["metrics"].items():
            yield {
                "setting": row["setting"],
                **settings[row["setting"]],
                "policy": row["policy"],
                "baseline": row["baseline"],
                "metric": metric,
                "unit": "s" if metric.endswith("_s") else "count",
                "delta": interval["mean"],
                "ci_low": interval["low"],
                "ci_high": interval["high"],
                "seeds": interval["runs"],
            }


def candidate_rows(study):
    groups = {}
    with (study / "events.jsonl").open() as stream:
        for line in stream:
            event = json.loads(line)
            if event["event"] != "candidate_decided":
                continue
            key = event["setting"], event["policy"]
            row = groups.setdefault(
                key,
                {
                    "setting": key[0],
                    "policy": key[1],
                    "attempts": 0,
                    "eligible": 0,
                    "proposed": 0,
                    "admitted": 0,
                    "stale": 0,
                    "fallbacks": 0,
                    "overhead": [],
                },
            )
            row["attempts"] += 1
            for field, event_field in (
                ("eligible", "eligible"),
                ("proposed", "proposed"),
                ("admitted", "admitted"),
                ("stale", "stale"),
                ("fallbacks", "fallback"),
            ):
                row[field] += bool(event.get(event_field))
            if event["eligible"]:
                row["overhead"].append(
                    event.get("modeled_overhead_s", event.get("overhead_s", 0.0))
                )
    for row in groups.values():
        costs = row.pop("overhead")
        yield {
            **row,
            "stale_per_eligible": row["stale"] / row["eligible"] if row["eligible"] else None,
            "mean_overhead_s": sum(costs) / len(costs) if costs else None,
            "p95_overhead_s": percentile(costs, 0.95) if costs else None,
        }


def inference_rows(run):
    for stage, records in inference_by_stage(run).items():
        grouped = defaultdict(list)
        for record in records:
            name = record.get("provider") or record.get("model_requested") or record.get("model")
            grouped[name, record.get("context")].append(record)
        for (provider, context), group in grouped.items():
            latencies = [row["latency_s"] for row in group if row.get("latency_s") is not None]
            summary = summarize_inference(group)
            yield {
                "stage": stage,
                "provider": provider,
                "context": context,
                "latency_p50_s": percentile(latencies, 0.5) if latencies else None,
                "latency_p95_s": percentile(latencies, 0.95) if latencies else None,
                **summary,
            }


def _save(fig, output, stem):
    fig.savefig(output / f"{stem}.pdf", bbox_inches="tight")
    fig.savefig(output / f"{stem}.png", dpi=220, bbox_inches="tight")


def plot_comparisons(rows, calibration, config, output):
    import matplotlib.pyplot as plt

    base = [
        row
        for row in rows
        if row["capacity"] == 3
        and row["window_s"] == config["base_window_s"]
        and row["arrival"] == "burst"
        and row["prediction_error"] == 0
    ]
    direct = [
        row
        for row in base
        if (
            row["policy"] == "predictive"
            and row["baseline"] in ("own_agent_only", "fixed_reserve", "usage_forecast")
        )
        or (
            row["policy"].partition("_")[2] == "progress_full"
            and row["baseline"] == row["policy"].removesuffix("_full") + "_own"
        )
    ]
    display = {
        "own_agent_only": "History full − own",
        "fixed_reserve": "History full − fixed reserve",
        "usage_forecast": "History full − usage reserve",
    }
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8), sharex=True)
    for ax, metric, title in zip(
        axes, ("mean_completion_s", "p95_completion_s"), ("Mean completion", "p95 completion")
    ):
        groups = defaultdict(list)
        for row in direct:
            if row["metric"] == metric:
                groups[row["policy"], row["baseline"]].append(row)
        for (policy, baseline), group in groups.items():
            group.sort(key=lambda row: row["agents"])
            agents = [row["agents"] for row in group]
            labels = display.get(baseline, f"{policy.split('_')[0].capitalize()} full − own")
            (line,) = ax.plot(agents, [row["delta"] * 1000 for row in group], "o-", label=labels)
            ax.vlines(
                agents,
                [row["ci_low"] * 1000 for row in group],
                [row["ci_high"] * 1000 for row in group],
                colors=line.get_color(),
            )
        ax.axhline(0, color="0.5", linewidth=1)
        ax.set(
            title=title,
            xlabel="Concurrent agents",
            ylabel="Paired difference (ms)",
            xticks=[1, 2, 4, 8],
        )
        ax.grid(alpha=0.2)
    axes[1].legend(loc="best", fontsize=8, frameon=False)
    fig.suptitle(
        f"Admission comparisons · {config['data_agent']} · {len(config['seeds'])} paired seeds",
        fontsize=10,
    )
    fig.tight_layout()
    _save(fig, output, "admission-effects")
    plt.close(fig)

    predictor_effects = [
        row
        for row in base
        if row["policy"].partition("_")[2] == "progress_full"
        and row["baseline"] == "predictive"
        and row["metric"] in ("mean_completion_s", "p95_completion_s")
    ]
    if predictor_effects:
        fig, ax = plt.subplots(figsize=(7.4, 4.2))
        groups = defaultdict(list)
        for row in predictor_effects:
            groups[row["policy"], row["metric"]].append(row)
        for (policy, metric), group in groups.items():
            group.sort(key=lambda row: row["agents"])
            agents = [r["agents"] for r in group]
            label = (
                f"{policy.partition('_')[0].capitalize()} {metric.removesuffix('_completion_s')}"
            )
            (line,) = ax.plot(agents, [r["delta"] for r in group], "o-", label=label)
            ax.vlines(
                agents,
                [r["ci_low"] for r in group],
                [r["ci_high"] for r in group],
                colors=line.get_color(),
            )
        ax.axhline(0, color="0.5", linewidth=1)
        ax.set(
            title=f"External prediction versus history · {len(config['seeds'])} paired seeds",
            xlabel="Concurrent agents",
            ylabel="Paired completion difference (s)",
            xticks=[1, 2, 4, 8],
        )
        ax.grid(alpha=0.2)
        ax.legend(frameon=False)
        fig.tight_layout()
        _save(fig, output, "predictor-effects")
        plt.close(fig)

    fig, ax = plt.subplots(figsize=(6, 4.2))
    ax.plot([0, 1], [0, 1], color="0.55", linestyle="--", label="Perfect calibration")
    for name, fields in calibration.items():
        if name != "history" and name.partition("_")[2] != "progress":
            continue
        bins = fields["reuse"]["bins"]
        if bins:
            ax.plot(
                [row["probability"] for row in bins],
                [row["frequency"] for row in bins],
                "o-",
                label=f"{name} (n={fields['reuse']['count']})",
            )
    ax.set(
        xlim=(0, 1),
        ylim=(0, 1),
        xlabel="Mean predicted joint reuse probability",
        ylabel="Observed reuse frequency",
        title="Candidate reuse calibration",
    )
    ax.legend(fontsize=8, frameon=False)
    fig.tight_layout()
    _save(fig, output, "reuse-calibration")
    plt.close(fig)


def export(run, output, *, plots=True):
    study = run / "study"
    config = _read(study / "frozen_config.json")
    rows = list(comparison_rows(study))
    if not rows:
        raise ValueError("Study has no comparisons")
    calibration = _read(study / "forecast_calibration.json")
    if "history" not in calibration:
        calibration["history"] = {"reuse": _read(study / "calibration.json")}
    if output.exists() and any(output.iterdir()):
        raise ValueError("Analysis output is not empty; choose a fresh directory")
    if plots:
        __import__("matplotlib")
    output.mkdir(parents=True, exist_ok=True)
    _csv(output, "comparisons.csv", list(rows[0]), rows)
    _csv(
        output,
        "decisions.csv",
        (
            "setting",
            "policy",
            "attempts",
            "eligible",
            "proposed",
            "admitted",
            "stale",
            "fallbacks",
            "stale_per_eligible",
            "mean_overhead_s",
            "p95_overhead_s",
        ),
        candidate_rows(study),
    )
    _csv(
        output,
        "calibration.csv",
        ("predictor", "field", "count", "brier", "ece"),
        (
            {"predictor": name, "field": field, **{k: data[k] for k in ("count", "brier", "ece")}}
            for name, calib in calibration.items()
            for field, data in calib.items()
        ),
    )
    inference = list(inference_rows(run))
    (output / "inference.json").write_text(json.dumps(inference, indent=2) + "\n")
    live = run / "live" / "summary.json"
    if live.exists():
        fields = (
            "tasks",
            "failures",
            "predictor_failures",
            "exact_match",
            "f1",
            "quota_valid",
            "mean_completion_s",
            "p95_completion_s",
            "mean_required_wait_s",
            "p95_required_wait_s",
        )
        _csv(
            output,
            "live-qa.csv",
            ("policy", *fields),
            (
                {"policy": name, **{key: value.get(key) for key in fields}}
                for name, value in _read(live).items()
            ),
        )
    if plots:
        plot_comparisons(rows, calibration, config, output)
    summary = [
        "# Results for the report and poster",
        "",
        f"Workload: {config['data_agent']}.",
        f"Run commit: `{config.get('git_commit')}`. Paired seeds: {', '.join(map(str, config['seeds']))}.",
        "",
        "Four-agent burst at the saved base window and capacity three. "
        "Negative effects favor the named policy. Intervals resample whole paired seeds.",
        "",
    ]
    for row in rows:
        if (
            row["agents"] == 4
            and row["capacity"] == 3
            and row["window_s"] == config["base_window_s"]
            and row["arrival"] == "burst"
            and row["prediction_error"] == 0
            and row["policy"] == "predictive"
            and row["baseline"] in ("own_agent_only", "fixed_reserve", "usage_forecast")
            and row["metric"] in ("mean_completion_s", "p95_completion_s")
        ):
            summary.append(
                f"- {row['metric'].replace('_s', '').replace('_', ' ')} against "
                f"`{row['baseline']}` was {row['delta'] * 1000:+.3f} ms "
                f"(95% interval {row['ci_low'] * 1000:+.3f} to {row['ci_high'] * 1000:+.3f} ms)."
            )
    summary.extend(
        [
            "",
            "Use comparisons.csv for all settings and decisions.csv for stale rejections, "
            "fallbacks, and modeled overhead. Use calibration.csv and inference.json to relate "
            "predictor quality to actual request costs. Live QA runs use fresh model actions.",
            "",
        ]
    )
    (output / "summary.md").write_text("\n".join(summary))
    return {"output": str(output), "comparison_rows": len(rows), "plots": plots}


def bundle(run, destination):
    """Package replay inputs and evidence from the run, excluding runtime and credentials."""
    required = (
        "traces/corpus.json",
        "traces/development.json",
        "traces/evaluation.json",
        "traces/manifest.json",
        "study/frozen_config.json",
        "study/runs.json",
    )
    if any(not (run / name).is_file() for name in required):
        raise ValueError("A complete study and its frozen trace inputs are required")
    if destination.exists():
        raise ValueError("Bundle destination already exists")
    roots = ("traces", "forecasts", "study", "live", "fidelity", "figures")
    extensions = {".json", ".jsonl", ".csv", ".md", ".png", ".pdf"}
    files = [
        path
        for root in roots
        if not (run / root).is_symlink()
        for path in (run / root).rglob("*")
        if path.is_file() and not path.is_symlink() and path.suffix in extensions
    ]
    files.extend(
        run / name
        for name in (
            "REPORT.md",
            "pipeline_config.json",
            "inference_summary.json",
            "reference.json",
            "status.json",
            "packages.txt",
        )
        if (run / name).is_file() and not (run / name).is_symlink()
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as target:
        try:
            with tarfile.open(fileobj=target, mode="w:gz") as archive:
                manifest = []
                for path in sorted(files):
                    name = path.relative_to(run).as_posix()
                    with path.open("rb") as source:
                        checksum = hashlib.file_digest(source, "sha256").hexdigest()
                        source.seek(0)
                        archive.addfile(archive.gettarinfo(str(path), name), source)
                    manifest.append(f"{checksum}  {name}\n")
                payload = "".join(manifest).encode()
                info = tarfile.TarInfo("SHA256SUMS")
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
        except Exception:
            destination.unlink()
            raise
    with destination.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    return {"bundle": str(destination), "files": len(files), "sha256": checksum}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--bundle", type=Path, help="Archive the run and its checksum manifest")
    parser.add_argument("--no-plots", action="store_true")
    args = parser.parse_args()
    try:
        result = (
            bundle(args.run, args.bundle)
            if args.bundle
            else export(args.run, args.output or args.run / "figures", plots=not args.no_plots)
        )
        print(json.dumps(result, indent=2))
    except (ValueError, OSError, KeyError, ImportError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
