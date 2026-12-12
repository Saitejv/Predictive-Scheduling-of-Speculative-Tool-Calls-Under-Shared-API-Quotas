"""Decode public timing-only fixtures. No prompts, answers or provider calls."""

import json
from pathlib import Path

from quota_spec.upstream import HOTPOT_MAX_STEPS

ROOT = Path(__file__).resolve().parents[1] / "docs/evidence/paper"


def read_input(name):
    return json.loads((ROOT / name).read_text())


def cohort(n):
    raw = read_input(f"qa-{n}.json")
    tapes = []
    for item in raw["paths"]:
        steps = [
            dict(
                tool=tool,
                query=q,
                action=f"{tool}[{q}]",
                actor_duration_s=actor,
                tool_duration_s=duration,
                window=None,
            )
            for tool, q, actor, duration in item["steps"]
        ]
        if (
            not steps
            or len(steps) > HOTPOT_MAX_STEPS
            or item["forced"] != (steps[-1]["tool"] != "finish")
            or (item["forced"] and len(steps) != HOTPOT_MAX_STEPS)
        ):
            raise ValueError("Inconsistent termination in timing fixture")
        tapes.append(
            dict(
                task_id=item["id"],
                steps=steps,
                forced_finish=item["forced"],
                question="",
                answer="",
            )
        )
    if len(tapes) != n or len({t["task_id"] for t in tapes}) != n:
        raise ValueError("Missing or duplicate path")
    drafts = {
        m: [
            dict(task_id=tid, target_step=step, queries=qs, latency_s=delay, cost_usd=cost)
            for tid, step, qs, delay, cost in rows
        ]
        for m, rows in raw["drafts"].items()
    }
    return tapes, drafts
