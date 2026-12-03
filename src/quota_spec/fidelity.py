"""Compare recorded QA actions in replay and the live gateway without model calls."""

import argparse
import asyncio
import json
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

from .admission import AdmissionConfig, PredictiveAdmission
from .experiments import batches
from .gateway import Gateway
from .models import AgentState, load_tasks, nonnegative, positive_int
from .policies import CurrentCapacity, NoSpeculation
from .prediction import HistoryPredictor
from .replay import Replay
from .search import SearchCorpus


class RecordedAdmission:
    """Inject the same proposed decisions and delays into both schedulers."""

    def __init__(self, decisions, *, live=False):
        self.decisions = decisions
        self.live = live
        self.overhead_s = 0.0
        self.last_decision = {"recorded": True}

    def admit(self, observation):
        admitted, self.overhead_s = self.decisions.get(
            (observation.task_id, observation.completed_calls), (False, 0.0)
        )
        if self.live and self.overhead_s:
            time.sleep(self.overhead_s)
        return admitted


def controlled_tasks(tasks, service_s):
    return tuple(
        replace(
            task,
            steps=tuple(
                replace(step, duration_s=service_s, candidate_duration_s=service_s)
                for step in task.steps
            ),
            final_candidate_duration_s=service_s if task.final_candidate else 0,
        )
        for task in tasks
    )


async def _run_live(tasks, evidence, policy, capacity, window_s, service_s):
    async def tool(call):
        await asyncio.sleep(service_s)
        return evidence[call]

    gateway = Gateway(tool, capacity, window_s, policy, expected_duration_s=service_s)

    async def wait_until(when):
        delay = when - gateway.now()
        if delay > 0:
            await asyncio.sleep(delay)

    async def agent(task):
        await wait_until(task.arrival_s)
        arrival = gateway.now()
        deadline = None if task.deadline_s is None else arrival + (task.deadline_s - task.arrival_s)
        history, results = [], []
        phases = [(s.think_s, s.required, s.candidate, s.candidate_delay_s) for s in task.steps]
        if not phases or task.final_think_s or task.final_candidate:
            phases.append(
                (task.final_think_s, None, task.final_candidate, task.final_candidate_delay_s)
            )
        for think_s, required, candidate, candidate_delay in phases:
            now = gateway.now()
            await gateway.observe(
                AgentState(
                    task.task_id,
                    now,
                    len(history),
                    "thinking",
                    now,
                    deadline,
                    task.task_context,
                    tuple(history[-8:]),
                    json.dumps(results[-1], ensure_ascii=False)[:1024] if results else "",
                )
            )
            if candidate is not None and candidate_delay < think_s:
                await wait_until(now + candidate_delay)
                await gateway.speculate(task.task_id, candidate)
            await wait_until(now + think_s)
            if required is not None:
                results.append(await gateway.required(task.task_id, required))
                history.append(required)
        completion_s = gateway.now() - arrival
        await gateway.finish_task(task.task_id)
        return replace(task, arrival_s=arrival, deadline_s=deadline), completion_s, history, results

    try:
        outcomes = await asyncio.gather(*(agent(task) for task in tasks))
    finally:
        await gateway.close()
    return outcomes, gateway.events


def dispatches_by_window(events):
    return dict(
        sorted(
            Counter(
                event["window_index"] for event in events if event["event"] == "call_started"
            ).items()
        )
    )


async def compare(
    tasks, corpus, *, capacity, window_s, service_s, policy_name, planning_policy=None
):
    nonnegative(service_s, "service_s")
    tasks = controlled_tasks(tasks, service_s)
    evidence = {
        call: corpus.search(json.loads(call.arguments_json)["query"])
        for call in dict.fromkeys(
            call
            for task in tasks
            for call in (
                *(step.required for step in task.steps),
                *(step.candidate for step in task.steps if step.candidate),
                *((task.final_candidate,) if task.final_candidate else ()),
            )
        )
    }
    if policy_name == "predictive":
        if planning_policy is None:
            raise ValueError("A development-trained planning policy is required")
        plan = Replay(tasks, capacity, window_s, expected_duration_s=service_s).run(planning_policy)
        decisions = {
            (event["task_id"], event["step"]): (event["proposed"], event["modeled_overhead_s"])
            for event in plan.events
            if event["event"] == "candidate_decided" and event["eligible"]
        }
        live_policy, replay_policy = (
            RecordedAdmission(decisions, live=True),
            RecordedAdmission(decisions),
        )
    elif policy_name == "current_capacity":
        live_policy, replay_policy = CurrentCapacity(), CurrentCapacity()
    elif policy_name == "no_speculation":
        live_policy, replay_policy = NoSpeculation(), NoSpeculation()
    else:
        raise ValueError(f"Unknown fidelity policy: {policy_name}")

    live, live_events = await _run_live(tasks, evidence, live_policy, capacity, window_s, service_s)
    replay = Replay(
        tuple(task for task, *_ in live), capacity, window_s, expected_duration_s=service_s
    ).run(replay_policy)
    live_windows = dispatches_by_window(live_events)
    replay_windows = dispatches_by_window(replay.events)
    waits = Counter()
    for event in live_events:
        if event["event"] == "required_wait":
            waits[event["task_id"]] += event["wait_s"]
    steps = {}
    for event in replay.events:
        if event["event"] == "required_ready":
            steps.setdefault(event["task_id"], []).append(event["step"])
    rows = []
    for task, live_completion, queries, results in live:
        task_id = task.task_id
        replay_queries = [task.steps[index].required for index in steps.get(task_id, [])]
        replay_completion = replay.metrics["per_agent_completion_s"][task_id]
        replay_wait = replay.metrics["per_agent_wait_s"][task_id]
        rows.append(
            {
                "task_id": task_id,
                "arrival_s": task.arrival_s,
                "queries_equal": queries == replay_queries,
                "results_equal": results == [evidence[call] for call in replay_queries],
                "live_completion_s": live_completion,
                "replay_completion_s": replay_completion,
                "completion_delta_s": live_completion - replay_completion,
                "live_wait_s": waits[task_id],
                "replay_wait_s": replay_wait,
                "wait_delta_s": waits[task_id] - replay_wait,
            }
        )
    summary = {
        "tasks": len(rows),
        "required_queries_and_results_equal": all(
            row["queries_equal"] and row["results_equal"] for row in rows
        ),
        "quota_valid": all(
            n <= capacity for n in (*live_windows.values(), *replay_windows.values())
        ),
        "live_dispatches_by_window": live_windows,
        "replay_dispatches_by_window": replay_windows,
        "live_reuse": sum(e["event"] == "result_reused" for e in live_events),
        "live_joins": sum(e["event"] == "inflight_joined" for e in live_events),
        "replay_reuse": sum(e["event"] == "result_reused" for e in replay.events),
        "replay_joins": sum(e["event"] == "inflight_joined" for e in replay.events),
        "mean_abs_completion_delta_s": sum(abs(row["completion_delta_s"]) for row in rows)
        / len(rows),
        "mean_abs_wait_delta_s": sum(abs(row["wait_delta_s"]) for row in rows) / len(rows),
    }
    return summary, rows, live_events, replay.events


async def evaluate(
    data, output, *, count, capacity, window_s, service_s, arrival, policies, frozen
):
    positive_int(count, "count")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Fidelity output is not empty; use a fresh directory")
    corpus = SearchCorpus.load(data / "corpus.json")
    traces = load_tasks(json.loads((data / "evaluation.json").read_text()))
    if count > len(traces):
        raise ValueError("Requested count exceeds available evaluation tasks")
    group = next(batches(traces[:count], count, 7, arrival, window_s))
    planning_policy = None
    if "predictive" in policies:
        history = HistoryPredictor.fit(
            load_tasks(json.loads((data / "development.json").read_text()))
        )
        config = (
            AdmissionConfig(**frozen["admission"])
            if frozen
            else AdmissionConfig(horizon_s=window_s * 3)
        )
        planning_policy = PredictiveAdmission(history, config)
    output.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name in policies:
        result, rows, live_events, replay_events = await compare(
            group,
            corpus,
            capacity=capacity,
            window_s=window_s,
            service_s=service_s,
            policy_name=name,
            planning_policy=planning_policy,
        )
        summary[name] = result
        (output / f"{name}-outcomes.json").write_text(json.dumps(rows, indent=2) + "\n")
        for kind, events in (("live", live_events), ("replay", replay_events)):
            (output / f"{name}-{kind}-events.jsonl").write_text(
                "".join(json.dumps(event) + "\n" for event in events)
            )
    (output / "summary.json").write_text(
        json.dumps(
            {
                "capacity": capacity,
                "window_s": window_s,
                "service_s": service_s,
                "arrival": arrival,
                "policies": summary,
            },
            indent=2,
        )
        + "\n"
    )
    if not all(
        p["quota_valid"] and p["required_queries_and_results_equal"] for p in summary.values()
    ):
        raise ValueError("Fidelity check found a quota or required-result mismatch")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, default=4)
    parser.add_argument("--capacity", type=int, default=3)
    parser.add_argument("--window-s", type=float)
    parser.add_argument("--service-s", type=float, default=0.01)
    parser.add_argument("--arrival", choices=("burst", "staggered"), default="burst")
    parser.add_argument("--frozen-config", type=Path)
    parser.add_argument(
        "--policies",
        nargs="+",
        choices=("no_speculation", "current_capacity", "predictive"),
        default=["no_speculation", "current_capacity", "predictive"],
    )
    args = parser.parse_args()
    try:
        frozen = json.loads(args.frozen_config.read_text()) if args.frozen_config else None
        if args.window_s is not None and frozen:
            raise ValueError("Choose either --window-s or --frozen-config")
        window = frozen["base_window_s"] if frozen else args.window_s
        summary = asyncio.run(
            evaluate(
                args.data,
                args.output,
                count=args.count,
                capacity=args.capacity,
                window_s=0.1 if window is None else window,
                service_s=args.service_s,
                arrival=args.arrival,
                policies=list(dict.fromkeys(args.policies)),
                frozen=frozen,
            )
        )
    except (ValueError, OSError, KeyError) as exc:
        parser.error(str(exc))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
