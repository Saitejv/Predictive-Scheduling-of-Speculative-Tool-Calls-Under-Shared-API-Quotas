"""Export timing and equality information only, from the private capture archive."""

import json
from pathlib import Path

from compare_instant_tools import EVIDENCE, HOTPOT_INPUTS, RETAIL_INPUT, read

from quota_spec.ecommerce import READ_ONLY_TOOLS
from quota_spec.frozen_replay import load_dataset


def hotpot(dataset, bank):
    tapes = load_dataset(dataset)["tapes"]
    ids = {t["task_id"]: str(i) for i, t in enumerate(tapes)}
    keys = {}

    def encode(tid, q):
        return str(keys.setdefault((tid, q), len(keys)))

    paths = []
    for t in tapes:
        tid = t["task_id"]
        steps = [
            [s["tool"], encode(tid, s["query"]), s["actor_duration_s"], s["tool_duration_s"]]
            for s in t["steps"]
        ]
        paths.append({"id": ids[tid], "forced": t["forced_finish"], "steps": steps})
    drafts = {}
    for method, rows in read(bank).items():
        drafts[method] = [
            [
                ids[r["task_id"]],
                r["target_step"],
                [encode(r["task_id"], q) for q in r["queries"]],
                r["latency_s"],
                r["cost_usd"],
            ]
            for r in rows
        ]
    return {"paths": paths, "drafts": drafts}


def retail():
    # The local adapter has already versioned exact arguments across mutations.
    # Rebuild the public records from an allowlist rather than exporting metadata.
    def call(row):
        if row is None:
            return None
        ident = json.loads(row["arguments_json"])["identity"]
        if type(ident) is not int:
            raise ValueError("Expected an opaque call identity")
        return {"tool": row["tool"], "arguments_json": json.dumps({"identity": ident})}

    tasks = []
    for t in read(RETAIL_INPUT):
        steps = []
        for s in t["steps"]:
            if s["candidate"] and s["candidate"]["tool"] not in READ_ONLY_TOOLS:
                raise ValueError("Unsafe Retail candidate")
            steps.append(
                {
                    **{
                        k: s[k]
                        for k in (
                            "think_s",
                            "duration_s",
                            "candidate_duration_s",
                            "candidate_delay_s",
                            "quota_required",
                            "candidate_trigger",
                        )
                    },
                    "required": call(s["required"]),
                    "candidate": call(s["candidate"]),
                }
            )
        if t["final_candidate"] is not None:
            raise ValueError("Unexpected terminal candidate")
        tasks.append(
            {
                "task_id": t["task_id"],
                "arrival_s": 0,
                "steps": steps,
                "final_think_s": t["final_think_s"],
                "final_candidate": None,
                "final_candidate_delay_s": t["final_candidate_delay_s"],
            }
        )
    return tasks


def main():
    root = Path("docs/evidence/paper")
    root.mkdir(parents=True, exist_ok=True)
    for n, inputs in HOTPOT_INPUTS.items():
        (root / f"qa-{n}.json").write_text(json.dumps(hotpot(*inputs), allow_nan=False) + "\n")
    (root / "retail.json").write_text(json.dumps(retail(), allow_nan=False) + "\n")
    invoices = RETAIL_INPUT.with_name("inference.jsonl").read_text().splitlines()
    bills = [
        [r["episode"], r["step"], r["cost_usd"]]
        for r in map(json.loads, invoices)
        if r["role"] == "speculative_actor"
    ]
    f = read(EVIDENCE / "luna-deepseek-poster-figures.json")
    costs = {
        "actor_usd": {
            **f["hotpotqa_actor_bills_usd"],
            "retail": f["retail_summary"]["actor_bill_usd"],
        },
        "retail_drafts": bills,
    }
    (root / "costs.json").write_text(json.dumps(costs, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
