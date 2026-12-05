"""Record paired drafts that vary the completed history or current Thought."""

import argparse
import asyncio
import json
import math
import os
from pathlib import Path

import httpx
from replay_same_actor_paths import THOUGHT_BANKS, draft_window_coverage

from quota_spec.artifacts import write_json
from quota_spec.frozen_replay import load_dataset
from quota_spec.multi_agent import ObservedEvents
from quota_spec.quota_speculation import (
    direct_prompt,
    direct_thought_comparison_prompt,
    parse_queries,
)
from quota_spec.transport import LiveChat

MODEL = "google/gemini-2.5-flash-lite"
QUESTION_ONLY = "question_only_w2"
FULL_HISTORY = "full_history_w2"


def prompts(dataset, tape, target, *, compare_thought=False):
    steps = tape["steps"]
    previous = steps[target - 2] if target > 1 else None
    completed = steps[: max(0, target - 2)]
    question = f"Question: {tape['question']}\n"
    history = [question]
    for index, step in enumerate(completed, 1):
        observation = step["observed_excerpt"]
        if step["tool"] == "search":
            ref = step["tool_result"]
            root = dataset / "parts" / tape["shard"] if "shard" in tape else dataset
            store = {"live": "live-capture", "bank": "completion"}[ref["store"]]
            result = json.loads((root / store / "blobs" / (ref["blob"] + ".json")).read_text())
            observation = result["state_after"]["obs"]
        history.append(
            f"\nThought {index}: {step['thought']}\nAction {index}: {step['action']}"
            f"\nObservation {index}: {observation}\n"
        )
    action = previous["action"] if previous else None
    seen = sorted({step["query"] for step in steps[: target - 1] if step["tool"] == "search"})
    if compare_thought:
        thought = previous["thought"] if previous else ""
        return [
            (
                name,
                direct_thought_comparison_prompt(
                    "",
                    "".join(history),
                    target,
                    2,
                    action,
                    seen,
                    in_flight_thought=note,
                ),
            )
            for name, note in zip(THOUGHT_BANKS, ("", thought), strict=True)
        ]
    return [
        (name, direct_prompt("", prefix, target, 2, action, seen))
        for name, prefix in ((QUESTION_ONLY, question), (FULL_HISTORY, "".join(history)))
    ]


async def collect(
    dataset, reference_bank, output, max_usd, *, compare_thought=False, complete_bank=None
):
    if not math.isfinite(max_usd) or max_usd <= 0:
        raise ValueError("Draft collection requires a positive finite budget")
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise ValueError("Set OPENROUTER_API_KEY")
    tapes = load_dataset(dataset)["tapes"]
    bank_names = THOUGHT_BANKS if compare_thought else (QUESTION_ONLY, FULL_HISTORY)
    previous = {name: {} for name in bank_names}
    if complete_bank is None:
        windows, _ = draft_window_coverage(tapes, json.loads(reference_bank.read_text()))
    else:
        prior = json.loads(complete_bank.read_text())
        _, coverage = draft_window_coverage(tapes, prior, bank_names)
        windows = {(row["task_id"], row["target_step"] - 1) for row in coverage["excluded_windows"]}
        if not windows:
            raise ValueError("Both draft banks already cover all eligible windows")
        previous = {
            name: {(row["task_id"], row["target_step"]): row for row in prior[name]}
            for name in bank_names
        }
    by_id = {row["task_id"]: row for row in tapes}
    output.mkdir(parents=True, exist_ok=False)
    async with httpx.AsyncClient(timeout=30) as client:
        catalog = await client.get("https://openrouter.ai/api/v1/models")
        catalog.raise_for_status()
        model = next(row for row in catalog.json()["data"] if row["id"] == MODEL)
        chat = LiveChat(
            client,
            key,
            {MODEL: model["pricing"]},
            output,
            ObservedEvents(output / "events.jsonl"),
            max_usd,
            2 * len(windows),
            MODEL,
            MODEL,
            reserve_unknown_cost=True,
            supported_parameters={MODEL: model.get("supported_parameters", [])},
        )

        async def pair(task_id, source_step):
            target = source_step + 1
            saved = {}
            rows = {}
            cases = prompts(dataset, by_id[task_id], target, compare_thought=compare_thought)
            for name, prompt in cases:
                if (task_id, target) in previous[name]:
                    saved[prompt] = previous[name][task_id, target]
            if source_step % 2:
                cases.reverse()
            for name, prompt in cases:
                episode = f"{task_id}:{target}:{name}"
                if prompt not in saved:
                    content = await chat.call(prompt, "speculative_actor", episode, target)
                    record = next(
                        row for row in reversed(chat.records) if row["episode"] == episode
                    )
                    saved[prompt] = {
                        "task_id": task_id,
                        "target_step": target,
                        "queries": [action[7:-1] for action in parse_queries(content, 2)],
                        "latency_s": record["latency_s"],
                        "cost_usd": record["budget_charge_usd"],
                    }
                rows[name] = saved[prompt]
            return rows

        completed = await asyncio.gather(*(pair(t, i) for t, i in sorted(windows)))
    for row in completed:
        for name, entry in row.items():
            previous[name].setdefault((entry["task_id"], entry["target_step"]), entry)
    write_json(
        output / "draft_bank.json",
        {name: [rows[k] for k in sorted(rows)] for name, rows in previous.items()},
    )
    write_json(
        output / "collection.json",
        {
            "model": MODEL,
            "windows": len(windows),
            "requests": chat.requests,
            "charged_usd": chat.spent,
            "max_usd": max_usd,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--reference-bank", type=Path)
    source.add_argument("--complete-bank", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-usd", type=float, default=0.50)
    parser.add_argument("--compare-thought", action="store_true")
    args = parser.parse_args()
    asyncio.run(
        collect(
            args.dataset,
            args.reference_bank,
            args.output,
            args.max_usd,
            compare_thought=args.compare_thought,
            complete_bank=args.complete_bank,
        )
    )
