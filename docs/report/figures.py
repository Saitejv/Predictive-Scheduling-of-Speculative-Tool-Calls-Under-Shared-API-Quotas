"""Regenerate vector figures from the paper release and make paper-oracle."""

import json
from pathlib import Path

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

HERE = Path(__file__).resolve().parent
DATA = HERE / "data" if (HERE / "data").is_dir() else HERE.parent / "evidence/paper"


def read(path):
    return json.loads(path.read_text())


ink, blue, rust, gray = "#192f40", "#006c79", "#ba4c23", "#526270"
mpl.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 8,
        "pdf.fonttype": 42,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.spines.bottom": False,
        "axes.labelcolor": ink,
        "axes.titlecolor": ink,
        "text.color": ink,
        "xtick.color": gray,
        "ytick.color": gray,
        "xtick.major.size": 0,
        "ytick.major.size": 0,
    }
)


def save(fig, name):
    fig.savefig(HERE / (name + ".pdf"), bbox_inches="tight", pad_inches=0.025)
    plt.close(fig)


def example():
    fig, ax = plt.subplots(figsize=(3.35, 1.36))
    ax.set(xlim=(2.38, 4.95), ylim=(-0.54, 2.14))
    ax.axis("off")
    ax.axvline(4, ymin=0.16, ymax=0.93, color=gray, lw=0.9, ls="--")
    ax.text(4.05, 1.86, "Quota refills", fontsize=7.4)
    for y, label in [(1.51, "Spend"), (0.45, "Reserve")]:
        ax.text(2.38, y, label, weight="bold", va="center")
        ax.plot([3, 4.8], [y - 0.16] * 2, color="#ced7d9", lw=0.7, zorder=-1)
    for start, end, y, c, label in [
        (3, 3.74, 1.57, rust, "A: early read"),
        (3.2, 4, 1.18, "#f5dfd0", "B waits 0.8 s"),
        (4, 4.79, 1.18, blue, "B: required"),
        (3.2, 3.99, 0.45, blue, "B: required"),
    ]:
        ax.barh(y, end - start, left=start, height=0.35, color=c)
        ax.text(
            (start + end) / 2,
            y,
            label,
            color=ink if c.startswith("#f5") else "white",
            ha="center",
            va="center",
            fontsize=6.65,
        )
    for x in [3, 3.2, 4, 4.8]:
        ax.text(x, -0.08, f"{x:.1f}", ha="center", va="top", fontsize=7)
    ax.text(2.38, -0.08, "Time (s)", va="top", fontsize=7)
    save(fig, "timeline")


def breakdown():
    f = read(DATA / "reference.json")["hotpotqa_80"]["tight_4_workers"]
    tasks = read(DATA / "qa-80.json")["paths"]
    scale = 1000 * sum(s[0] == "search" for t in tasks for s in t["steps"]) / len(tasks)
    base = f["no_speculation"]
    fig, ax = plt.subplots(figsize=(3.25, 1.68))
    for y, (name, label) in enumerate(
        [
            ("quota_guard", "QuotaGuard"),
            ("usage_reserve", "Usage"),
            ("fixed_reserve", "Fixed"),
            ("current_capacity", "Current"),
        ]
    ):
        r = f["direct_w2_" + name]
        net = 1000 * (base["mean_completion_s"] - r["mean_completion_s"])
        wait = scale * (r["mean_required_wait_s"] - base["mean_required_wait_s"])
        ax.barh(y, -wait, color=rust, height=0.58)
        ax.barh(y, net + wait, color=blue, height=0.58)
        ax.scatter(net, y, s=27, color=ink, edgecolor="white", lw=0.6, zorder=3)
        ax.text(500, y, f"{net:+.0f}", va="center", weight="bold", fontsize=7.4)
        ax.text(-720, y, label, ha="right", va="center", fontsize=7.4)
    ax.set(yticks=[], xticks=[-600, -300, 0, 300], xlim=(-700, 660), ylim=(-0.55, 3.55))
    ax.axvline(0, color=ink, lw=0.7)
    ax.set_xlabel("Milliseconds saved per question")
    ax.legend(
        handles=[
            Line2D([], [], color=c, lw=5, label=l)
            for c, l in [(rust, "Added wait"), (blue, "Service hidden")]
        ]
        + [Line2D([], [], marker="o", linestyle="", color=ink, label="Net", ms=4)],
        ncol=3,
        frameon=False,
        loc="lower right",
        bbox_to_anchor=(1.04, 0.96),
        handlelength=1,
        columnspacing=1,
        fontsize=7.3,
    )
    save(fig, "decomposition")


def sweep():
    f = read(DATA / "sweep.json")["sweep_s"]
    fig, axs = plt.subplots(1, 2, figsize=(6.95, 2.16), sharey=True)
    x = [0.1, 0.25, 0.5, 1, 2, 3, 5]
    for ax, quota, title in zip(
        axs, ["6/4s", "12/3s"], ["(a)   6 calls per 4 seconds", "(b)   12 calls per 3 seconds"]
    ):
        ax.set_title(title, loc="left", weight="bold", fontsize=9)
        ax.set(xscale="log", ylim=(-9, 21), yticks=[-5, 0, 5, 10, 15, 20], xlim=(0.084, 5.8))
        ax.set_xticks(x, [str(t) for t in x])
        ax.minorticks_off()
        ax.grid(axis="y", color="#dce4e6", lw=0.6)
        ax.axhline(0, color=gray, lw=0.8)
        for name, label, fmt, c in [
            ("current_capacity", "Current Capacity", "o-", rust),
            ("usage_reserve", "Usage Reserve", "s--", blue),
        ]:
            rows = [f[f"{quota}, {t}s"] for t in x]
            ys = [100 * (1 - r[name] / r["no_speculation"]) for r in rows]
            ax.plot(
                x,
                ys,
                fmt,
                color=c,
                lw=1.5,
                ms=5 if fmt == "o-" else 3.5,
                mfc=c if fmt == "o-" else "white",
                label=label,
            )
        ax.set_xlabel("Modeled Search time (s, log scale)")
    axs[0].set_ylabel("Mean time saved (%)")
    axs[1].legend(frameon=False, loc="lower right", fontsize=7.6)
    fig.subplots_adjust(wspace=0.11)
    save(fig, "sweep")


def ceilings():
    path = DATA / "paper-oracle.json"
    oracle = read(path if path.exists() else HERE.parents[1] / "results/paper-oracle.json")[
        "summary_s"
    ]
    fig, ax = plt.subplots(figsize=(3.24, 1.17))
    for y, label, row in [
        (1, "QA", oracle["hotpotqa_112"]["all"]),
        (0, "Retail", oracle["retail_15"]),
    ]:
        ax.text(-0.025, y, label, va="center", ha="right", weight="bold")
        base = row["no_speculation"]
        left = 0
        for width, c in zip(
            [
                row["instant_no_quota"],
                row["usage_reserve"] - row["instant_no_quota"],
                base - row["usage_reserve"],
            ],
            [ink, "#c9d9dd", blue],
        ):
            ax.barh(y, width / base, left=left, height=0.69, color=c)
            ax.text(
                1.03 if c == blue else left + width / base / 2,
                y,
                f"{width:.2f}",
                color=ink if c != ink else "white",
                ha="left" if c == blue else "center",
                va="center",
                fontsize=7.5,
            )
            left += width / base
    ax.axis("off")
    ax.set_xlim(0, 1.15)
    ax.legend(
        handles=[
            Line2D([], [], color=c, lw=5, label=l)
            for c, l in [(ink, "Actor"), ("#c9d9dd", "Remaining gap"), (blue, "Saved")]
        ],
        ncol=3,
        frameon=False,
        loc="lower right",
        bbox_to_anchor=(1.05, 0.96),
        handlelength=1,
        columnspacing=1,
        fontsize=7.3,
    )
    save(fig, "headroom")


if __name__ == "__main__":
    example()
    breakdown()
    sweep()
    ceilings()
