"""Deterministic discrete-event replay with serial per-task dependencies."""

import heapq
import math
import time
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Callable

from .models import (
    AgentState,
    Call,
    KnownExecution,
    Observation,
    QueuedCall,
    Snapshot,
    Step,
    Task,
    nonnegative,
)
from .policies import NoSpeculation, Policy, quota_draft_width
from .quota import FixedWindowQuota

DecisionKey = tuple[str, int]


@dataclass
class Execution:
    task_id: str
    call: Call
    finish_s: float
    speculative: bool
    used: bool = False
    done: bool = False
    cancelled: bool = False
    started_s: float = 0.0
    waiters: list[tuple[str, int, float]] = field(default_factory=list)
    quota_required: bool = True


def percentile(values: list[float], fraction: float) -> float:
    """Nearest-rank percentile; intentionally explicit for small pilot samples."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)] if ordered else 0.0


@dataclass
class ReplayResult:
    metrics: dict
    events: list[dict]
    decisions: dict[DecisionKey, bool]


class Replay:
    # Unblocked required work wins ties with optional dispatch. An owner's
    # deferred action publishes after its own decision has settled.
    PRIORITY = {
        "finish": 0,
        "required": 1,
        "enter": 2,
        "refill": 3,
        "decision": 4,
        "candidate_resume": 5,
        "candidate": 6,
    }

    def __init__(
        self,
        tasks: tuple[Task, ...],
        capacity: int,
        window_s: float,
        *,
        required_order="fifo",
        expected_duration_s=1.0,
        nonblocking_admission=False,
        submitted_together=False,
    ):
        if not tasks or len({t.task_id for t in tasks}) != len(tasks):
            raise ValueError("Provide nonempty tasks with unique IDs")
        self.tasks = {t.task_id: t for t in tasks}
        self.capacity, self.window_s = capacity, window_s
        if required_order not in ("fifo", "progress"):
            raise ValueError("required_order must be fifo or progress")
        nonnegative(expected_duration_s, "expected_duration_s")
        self.expected_duration_s = expected_duration_s
        self.required_order = required_order
        self.nonblocking_admission = nonblocking_admission
        self.submitted_together = submitted_together
        FixedWindowQuota(capacity, window_s)  # Fail before beginning an experiment.

    def run(
        self,
        policy: Policy | None = None,
        *,
        forced: dict[DecisionKey, bool] | None = None,
        decide: Callable[[Observation, DecisionKey, dict], bool] | None = None,
        pre_gate=False,
        legacy_guard_feedback=False,
    ) -> ReplayResult:
        started = time.perf_counter()
        policy = policy or NoSpeculation()
        # Older Retail runs never notified adaptive guards of required waits.
        observe_wait = None if legacy_guard_feedback else getattr(policy, "observe_wait", None)
        record_dispatch = getattr(policy, "record_speculative_dispatch", None)
        forced = forced or {}
        quota = FixedWindowQuota(self.capacity, self.window_s)
        heap: list[tuple] = []
        queue: deque = deque()
        cache: dict[tuple[str, Call], Execution] = {}
        executions: list[Execution] = []
        completed = {tid: 0 for tid in self.tasks}
        finish_times: dict[str, float] = {}
        waiting = {tid: 0.0 for tid in self.tasks}
        waits: list[float] = []
        events: list[dict] = []
        decisions: dict[DecisionKey, bool] = {}
        serial = 0
        scheduled_refill: float | None = None
        reuse_hits = 0
        agents: dict[str, AgentState] = {}
        histories: dict[str, list[Call]] = {tid: [] for tid in self.tasks}
        recent_required: list[float] = []
        last_task_started_s = None
        pending_submissions = len(self.tasks) if self.submitted_together else None
        blocked: set[DecisionKey] = set()
        withheld: set[DecisionKey] = set()
        modeled_overhead = 0.0
        prediction_available = 0.0
        revision = 0

        def proposal_active(tid, index):
            agent = agents.get(tid)
            if agent is None:
                return False
            if agent.phase == "thinking" and completed[tid] == index:
                return True
            return (
                step_at(tid, index).candidate_trigger == "previous_tool_start"
                and agent.phase == "running"
                and completed[tid] == index - 1
            )

        def schedule_draft(tid, index, step):
            if pre_gate:
                if isinstance(policy, NoSpeculation) or (
                    step.candidate is None and step.candidate_delay_s == 0
                ):
                    return
                width = getattr(policy, "admit_width", quota_draft_width)
                state = observed(tid, Call.search("generation gate"))
                if not width(state, 1):
                    log("draft_suppressed", task_id=tid, step=index)
                    return
                log("draft_started", task_id=tid, step=index)
            if step.candidate is not None:
                push(now + step.candidate_delay_s, "candidate", (tid, index))

        def schedule_following(tid, index):
            if index + 1 < len(self.tasks[tid].steps):
                next_step = self.tasks[tid].steps[index + 1]
                if next_step.candidate_trigger == "previous_tool_start":
                    schedule_draft(tid, index + 1, next_step)

        def step_at(tid, index):
            task = self.tasks[tid]
            if index < len(task.steps):
                return task.steps[index]
            return Step(
                task.final_think_s,
                Call("__answer__", "{}"),
                0,
                task.final_candidate,
                task.final_candidate_duration_s,
                candidate_delay_s=task.final_candidate_delay_s,
            )

        def finish_task(tid):
            finish_times[tid] = now
            log("task_finished", task_id=tid)
            agents.pop(tid, None)
            if self.nonblocking_admission:
                # Match the live gateway: discard the owner's registry at exit.
                # Cancelling a dispatched tool still leaves its quota spent.
                for key in tuple(cache):
                    if key[0] == tid:
                        execution = cache.pop(key)
                        if not execution.done:
                            execution.cancelled = True
                            log("call_cancelled", task_id=tid, speculative=execution.speculative)

        def push(at: float, kind: str, payload=None) -> None:
            nonlocal serial
            serial += 1
            heapq.heappush(heap, (at, self.PRIORITY[kind], serial, kind, payload))

        def log(kind: str, **fields) -> None:
            events.append({"time_s": now, "event": kind, **fields})

        def release(key: DecisionKey) -> None:
            blocked.discard(key)
            if key in withheld:
                withheld.remove(key)
                push(now, "required", key)

        def advance(tid: str, index: int) -> None:
            completed[tid] += 1
            task = self.tasks[tid]
            if index + 1 == len(task.steps) and not (task.final_think_s or task.final_candidate):
                finish_task(tid)
            else:
                push(now, "enter", (tid, index + 1))

        def start(
            tid: str, call: Call, duration: float, speculative: bool, quota_required=True
        ) -> Execution:
            if quota_required and not quota.consume(now):
                raise RuntimeError("Execution started without quota")
            if speculative and quota_required and record_dispatch is not None:
                record_dispatch(quota.window_index)
            ex = Execution(
                tid, call, now + duration, speculative, started_s=now, quota_required=quota_required
            )
            if quota_required:
                cache[(tid, call)] = ex
            executions.append(ex)
            push(ex.finish_s, "finish", ex)
            log(
                "call_started" if quota_required else "local_action_started",
                task_id=tid,
                speculative=speculative,
                tool=call.tool,
                arguments_json=call.arguments_json,
                quota_remaining=quota.remaining(now),
                window_index=quota.window_index,
            )
            return ex

        def dispatch() -> None:
            nonlocal scheduled_refill
            while queue and quota.remaining(now):
                if self.required_order == "progress":
                    ordered = sorted(queue, key=lambda row: (-completed[row[0]], row[2]))
                    queue.clear()
                    queue.extend(ordered)
                tid, index, ready = queue.popleft()
                step = self.tasks[tid].steps[index]
                delay = now - ready
                waits.append(delay)
                waiting[tid] += delay
                if delay > 0 and observe_wait is not None:
                    observe_wait(delay)
                ex = start(tid, step.required, step.duration_s, False)
                ex.used = True
                ex.waiters.append((tid, index, ready))
                schedule_following(tid, index)
                agents[tid] = replace(
                    agents[tid],
                    observed_at_s=now,
                    phase="running",
                    phase_since_s=now,
                    history=tuple(histories[tid][-8:]),
                )
            if queue and scheduled_refill is None:
                scheduled_refill = quota.next_refill(now)
                push(scheduled_refill, "refill")

        def observed(tid, candidate):
            completed_executions = [ex for ex in executions if ex.done and ex.quota_required]
            observed_duration = (
                sum(ex.finish_s - ex.started_s for ex in completed_executions)
                / len(completed_executions)
                if completed_executions
                else self.expected_duration_s
            )
            snapshot = Snapshot(
                self.capacity,
                self.window_s,
                tuple(agents.values()),
                tuple(
                    KnownExecution(
                        ex.task_id,
                        ex.call,
                        ex.finish_s if ex.done else max(now, ex.started_s + observed_duration),
                    )
                    for ex in (cache.values() if self.nonblocking_admission else executions)
                    if not ex.cancelled and (ex.quota_required or not ex.done)
                ),
                tuple(
                    QueuedCall(t, self.tasks[t].steps[i].required, ready) for t, i, ready in queue
                ),
                tuple(t for t in recent_required if t >= now - self.window_s),
                pending_submissions=pending_submissions,
                last_task_started_s=last_task_started_s,
            )
            return Observation(
                now,
                tid,
                completed[tid],
                candidate,
                quota.remaining(now),
                len(queue),
                snapshot,
            )

        for task in self.tasks.values():
            push(task.arrival_s, "enter", (task.task_id, 0))

        while heap:
            now, _, _, kind, payload = heapq.heappop(heap)
            if kind == "finish" and payload.cancelled:
                continue
            if kind in ("enter", "finish", "refill"):
                revision += 1
            if kind == "enter":
                tid, index = payload
                if index == 0:
                    last_task_started_s = now
                    if pending_submissions is not None:
                        pending_submissions -= 1
                step = step_at(tid, index)
                agents[tid] = AgentState(
                    tid,
                    now,
                    completed[tid],
                    "thinking",
                    now,
                    self.tasks[tid].deadline_s,
                    self.tasks[tid].task_context,
                    tuple(histories[tid][-8:]),
                    self.tasks[tid].steps[index - 1].result_excerpt if index else "",
                )
                log("step_entered", task_id=tid, step=index)
                push(now + step.think_s, "required", payload)
                if step.candidate_trigger == "phase_entry":
                    schedule_draft(tid, index, step)
            elif kind in ("candidate", "candidate_resume"):
                tid, index = payload
                step = step_at(tid, index)
                key = (tid, index)
                active = proposal_active(tid, index)
                if self.nonblocking_admission and not active:
                    log("candidate_skipped", task_id=tid, step=index, stale=True)
                    decisions[key] = False
                    continue
                if now < prediction_available:
                    # The live gateway serializes prediction while tools keep running.
                    if not self.nonblocking_admission:
                        blocked.add(key)
                    push(prediction_available, "candidate_resume", payload)
                    continue
                state = observed(tid, step.candidate)
                # Do not issue duplicate work for a call already ready or in flight.
                eligible = (
                    active
                    and not queue
                    and state.quota_remaining > 0
                    and (tid, step.candidate) not in cache
                )
                if not eligible:
                    admitted = False
                elif key in forced:
                    admitted = forced[key]
                elif decide is not None:
                    admitted = decide(state, key, dict(decisions))
                else:
                    admitted = policy.admit(state)
                details = (
                    dict(getattr(policy, "last_decision", {}))
                    if eligible and key not in forced
                    else {}
                )
                overhead = getattr(policy, "overhead_s", 0.0) if details else 0.0
                modeled_overhead += overhead
                prediction_available = now + overhead
                decision = (
                    key,
                    admitted,
                    eligible,
                    details,
                    revision,
                    quota.window_index,
                    overhead,
                )
                if overhead:
                    if not self.nonblocking_admission:
                        blocked.add(key)
                    push(now + overhead, "decision", decision)
                else:
                    decisions[key] = admitted
                    log(
                        "candidate_decided",
                        task_id=tid,
                        step=index,
                        admitted=admitted,
                        proposed=admitted,
                        modeled_overhead_s=overhead,
                        eligible=eligible,
                        stale=False,
                        **details,
                    )
                    if admitted:
                        start(tid, step.candidate, step.candidate_duration_s, True)
                        revision += 1
                    release(key)
            elif kind == "decision":
                key, admitted, eligible, details, old_revision, window, overhead = payload
                tid, index = key
                remaining = quota.remaining(now)
                stale = (
                    revision != old_revision
                    or quota.window_index != window
                    or tid not in agents
                    or not proposal_active(tid, index)
                    or bool(queue)
                    or remaining < 1
                )
                proposed = admitted
                admitted = proposed and not stale
                decisions[tid, index] = admitted
                log(
                    "candidate_decided",
                    task_id=tid,
                    step=index,
                    admitted=admitted,
                    proposed=proposed,
                    modeled_overhead_s=overhead,
                    eligible=eligible,
                    stale=stale,
                    **details,
                )
                if admitted:
                    step = step_at(tid, index)
                    start(tid, step.candidate, step.candidate_duration_s, True)
                    revision += 1
                release(key)
            elif kind == "required":
                tid, index = payload
                if payload in blocked:
                    withheld.add(payload)
                    continue
                revision += 1
                if index == len(self.tasks[tid].steps):
                    finish_task(tid)
                    continue
                step = self.tasks[tid].steps[index]
                histories[tid].append(step.required)
                if step.quota_required:
                    recent_required.append(now)
                log("required_ready", task_id=tid, step=index)
                if not step.quota_required:
                    ex = start(tid, step.required, step.duration_s, False, quota_required=False)
                    ex.used = True
                    ex.waiters.append((tid, index, now))
                    agents[tid] = replace(
                        agents[tid],
                        observed_at_s=now,
                        phase="running",
                        phase_since_s=now,
                        history=tuple(histories[tid][-8:]),
                    )
                    schedule_following(tid, index)
                    continue
                ex = cache.get((tid, step.required))
                if ex is not None:
                    schedule_following(tid, index)
                    reuse_hits += 1
                    ex.used = True
                    waits.append(0.0)
                    log("result_reused" if ex.done else "inflight_joined", task_id=tid, step=index)
                    if ex.done:
                        advance(tid, index)
                    else:
                        ex.waiters.append((tid, index, now))
                        agents[tid] = replace(
                            agents[tid],
                            observed_at_s=now,
                            phase="running",
                            phase_since_s=now,
                            history=tuple(histories[tid][-8:]),
                        )
                else:
                    agents[tid] = replace(
                        agents[tid],
                        observed_at_s=now,
                        phase="queued",
                        phase_since_s=now,
                        history=tuple(histories[tid][-8:]),
                    )
                    queue.append((tid, index, now))
                    dispatch()
            elif kind == "finish":
                ex = payload
                ex.done = True
                log(
                    "call_finished" if ex.quota_required else "local_action_finished",
                    task_id=ex.task_id,
                    speculative=ex.speculative,
                )
                for tid, index, _ in ex.waiters:
                    advance(tid, index)
            elif kind == "refill":
                scheduled_refill = None
                log("quota_refilled")
                dispatch()

        if len(finish_times) != len(self.tasks):
            raise RuntimeError("Replay ended with incomplete tasks")
        durations = [finish_times[t.task_id] - t.arrival_s for t in self.tasks.values()]
        deadline_tasks = [t for t in self.tasks.values() if t.deadline_s is not None]
        deadline_misses = sum(finish_times[t.task_id] > t.deadline_s for t in deadline_tasks)
        spec = [ex for ex in executions if ex.speculative]
        metrics = {
            "tasks": len(self.tasks),
            "mean_completion_s": sum(durations) / len(durations),
            "p95_completion_s": percentile(durations, 0.95),
            "mean_required_wait_s": sum(waits) / len(waits) if waits else 0.0,
            "p95_required_wait_s": percentile(waits, 0.95),
            "deadline_tasks": len(deadline_tasks),
            "deadline_misses": deadline_misses,
            "deadline_completion_rate": 1 - deadline_misses / len(deadline_tasks)
            if deadline_tasks
            else None,
            "calls_started": sum(ex.quota_required for ex in executions),
            "local_actions_started": sum(not ex.quota_required for ex in executions),
            "speculative_calls": len(spec),
            "unused_speculative_calls": sum(not ex.used for ex in spec),
            "reuse_hits": reuse_hits,
            "per_agent_wait_s": waiting,
            "task_finish_s": finish_times,
            "per_agent_completion_s": {
                t.task_id: finish_times[t.task_id] - t.arrival_s for t in self.tasks.values()
            },
            "required_waits_s": waits,
            "modeled_decision_overhead_s": modeled_overhead,
            "required_order": self.required_order,
            "replay_wall_s": time.perf_counter() - started,
        }
        return ReplayResult(metrics, events, decisions)


def offline_reference(replay: Replay) -> ReplayResult:
    """Privileged greedy lookahead; never a deployable policy or global optimum.

    At each candidate, replay admit/reject using known future dependencies, while
    disabling undecided future speculation. Commit previous decisions identically
    to both branches. This isolates the value of accurate information for a pilot.
    """

    def decide(state: Observation, key: DecisionKey, previous: dict) -> bool:
        reject = replay.run(forced={**previous, key: False}).metrics
        admit = replay.run(forced={**previous, key: True}).metrics
        return (
            admit["mean_completion_s"] < reject["mean_completion_s"]
            and admit["deadline_misses"] <= reject["deadline_misses"]
        )

    return replay.run(decide=decide)
