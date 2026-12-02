"""Draw one paired, measured quota conflict from the archived study events."""

import argparse
import json
from pathlib import Path

OWNER = "5ae33c4d5542992f92d82262"
WAITER = "5adccd795542990d50227d2c"
SEED = 27
BATCH = 7


def select(events, policy, kind, task, **fields):
    return next(
        event
        for event in events
        if event["policy"] == policy
        and event["event"] == kind
        and event.get("task_id") == task
        and all(event.get(key) == value for key, value in fields.items())
    )


def quota_case(study):
    config = json.loads((study / "frozen_config.json").read_text())
    base_window = config["base_window_s"]
    runs = json.loads((study / "runs.json").read_text())
    base = next(
        row
        for row in runs
        if row["agents"] == 4
        and row["capacity"] == 3
        and row["window_s"] == base_window
        and row["arrival"] == "burst"
        and row["prediction_error"] == 0
    )
    events = []
    with (study / "events.jsonl").open() as stream:
        for line in stream:
            event = json.loads(line)
            if (event["setting"], event["seed"], event["batch"]) == (
                base["setting"],
                SEED,
                BATCH,
            ) and event["policy"] in ("own_agent_only", "predictive"):
                events.append(event)
    own = "own_agent_only"
    full = "predictive"
    early = select(events, own, "call_started", OWNER, speculative=True)
    owner_required = select(events, own, "call_started", OWNER, speculative=False)
    declined = select(events, full, "candidate_decided", OWNER, step=0)
    ready = select(events, own, "required_ready", WAITER, step=0)["time_s"]
    own_dispatch = select(events, own, "call_started", WAITER, speculative=False)["time_s"]
    full_dispatch = select(events, full, "call_started", WAITER, speculative=False)["time_s"]
    if early["arguments_json"] == owner_required["arguments_json"] or declined["admitted"]:
        raise ValueError("The selected trace no longer matches the quota-conflict case")
    if not full_dispatch == ready < own_dispatch == base_window:
        raise ValueError("The selected required call no longer waits exactly one boundary")
    return {
        "setting": base["setting"],
        "seed": SEED,
        "batch": BATCH,
        "owner_task_id": OWNER,
        "waiter_task_id": WAITER,
        "speculative_dispatch_s": early["time_s"],
        "full_rejection_s": declined["time_s"],
        "required_ready_s": ready,
        "own_required_dispatch_s": own_dispatch,
        "full_required_dispatch_s": full_dispatch,
        "added_wait_s": own_dispatch - ready,
        "window_s": base_window,
    }


def plot(case, output):
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8.5, 2.5), layout="constrained")
    ready = case["required_ready_s"]
    refill = case["window_s"]
    own_start = case["own_required_dispatch_s"]
    full_start = case["full_required_dispatch_s"]
    ax.axvline(refill, color="#667085", linestyle="--", linewidth=1.2)
    ax.hlines([0, 1], 0, refill + 0.01, color="#cbd5e1", linewidth=1)
    ax.plot([ready, own_start], [1, 1], color="#9a3412", linewidth=3)
    ax.plot(ready, 1, "o", color="#9a3412", markerfacecolor="white", markersize=8)
    ax.plot(own_start, 1, "o", color="#9a3412", markersize=8)
    ax.plot(full_start, 0, "o", color="#12635a", markersize=8)
    ax.plot(case["speculative_dispatch_s"], 1, "D", color="#9a3412", markersize=7)
    ax.plot(case["full_rejection_s"], 0, "x", color="#12635a", markersize=8)
    ax.annotate(
        "Optional dispatch",
        (case["speculative_dispatch_s"], 1),
        (3, 11),
        textcoords="offset points",
        fontsize=9,
    )
    ax.annotate(
        "Optional rejected",
        (case["full_rejection_s"], 0),
        (3, 11),
        textcoords="offset points",
        fontsize=9,
    )
    ax.annotate(
        "Required ready", (ready, 1), (0, -16), textcoords="offset points", ha="center", fontsize=9
    )
    ax.annotate(
        "Required starts",
        (full_start, 0),
        (0, -16),
        textcoords="offset points",
        ha="center",
        fontsize=9,
    )
    ax.text(
        (ready + own_start) / 2,
        1.16,
        f"{case['added_wait_s'] * 1000:.0f} ms wait",
        ha="center",
        color="#9a3412",
        fontsize=10,
        weight="bold",
    )
    ax.annotate(
        "Refill and dispatch",
        (own_start, 1),
        (-5, -16),
        textcoords="offset points",
        ha="right",
        fontsize=9,
    )
    ax.set(
        xlim=(-0.007, refill + 0.057),
        ylim=(-0.39, 1.45),
        yticks=[0, 1],
        yticklabels=["Cross-agent", "Own-agent"],
        xlabel="Replay time (s)",
    )
    ax.spines[["top", "left", "right"]].set_visible(False)
    ax.tick_params(axis="y", length=0, pad=8)
    fig.savefig(output.with_suffix(".pdf"))
    fig.savefig(output.with_suffix(".svg"))
    fig.savefig(output.with_suffix(".png"), dpi=260)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="Output path without extension")
    args = parser.parse_args()
    case = quota_case(args.study)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    plot(case, args.output)
    args.output.with_suffix(".json").write_text(json.dumps(case, indent=2) + "\n")


if __name__ == "__main__":
    main()
