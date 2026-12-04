"""Estimate Search demand before the next refill from observed worker progress."""

import time
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass

from .models import nonnegative, positive_int
from .quota import FixedWindowQuota


class RefillDemand:
    """Empirical no-queue demand trajectories fitted on development paths."""

    def __init__(self, tapes, tool_duration_s=None, *, use_current_age=False):
        self.rows = defaultdict(list)
        self.use_current_age = use_current_age
        for tape in tapes:
            steps = tape["steps"]
            starts, durations = [], []
            elapsed = 0.0
            for step in steps:
                elapsed += step["actor_duration_s"]
                starts.append(elapsed)
                duration = (
                    tool_duration_s
                    if step["tool"] == "search" and tool_duration_s is not None
                    else step["tool_duration_s"]
                )
                durations.append(duration)
                elapsed += duration
            for index, step in enumerate(steps):
                start = starts[index]
                future = tuple(
                    starts[j] - start
                    for j in range(index + 1, len(steps))
                    if steps[j]["tool"] == "search"
                )
                offsets = ((0.0,) if step["tool"] == "search" else ()) + future
                think = step["actor_duration_s"]
                self.rows[index, "thinking"].append(
                    (think, tuple(think + offset for offset in offsets))
                )
                self.rows[index, "running"].append((durations[index], future))

    @classmethod
    def from_tasks(cls, tasks, tool_duration_s=None, *, all_quota_tools=False):
        """Fit refill demand to quota-consuming Search calls or all charged tools."""
        tapes = (
            {
                "steps": [
                    {
                        "tool": "search"
                        if step.quota_required
                        and (all_quota_tools or step.required.tool == "search")
                        else "local",
                        "actor_duration_s": step.think_s,
                        "tool_duration_s": step.duration_s,
                    }
                    for step in task.steps
                ]
                + [
                    {
                        "tool": "finish",
                        "actor_duration_s": task.final_think_s,
                        "tool_duration_s": 0.0,
                    }
                ]
            }
            for task in tasks
        )
        return cls(tapes, tool_duration_s=tool_duration_s, use_current_age=True)

    def counts(self, agent, horizon, *, now_s=None):
        observed_at = now_s if self.use_current_age and now_s is not None else agent.observed_at_s
        age = observed_at - agent.phase_since_s
        rows = self.rows.get((agent.completed_calls, agent.phase), ())
        surviving = [offsets for duration, offsets in rows if duration >= age]
        counts = Counter(bisect_left(offsets, age + horizon) for offsets in surviving)
        if not counts:
            # Sparse deep/slow states: retain one slot when demand is unknown.
            counts[1] = 1
        total = sum(counts.values())
        return {count: n / total for count, n in counts.items()}


@dataclass(frozen=True)
class ArrivalReserve:
    """Protect a quota slot when more workers may start within this window."""

    workers: int
    grace_windows: float = 0.25

    def __post_init__(self):
        positive_int(self.workers, "workers")
        nonnegative(self.grace_windows, "grace_windows")
        if self.grace_windows > 1:
            raise ValueError("grace_windows must be at most one refill window")

    def slots(self, state):
        snapshot = state.snapshot
        if len(snapshot.agents) >= self.workers:
            return 0
        if snapshot.pending_submissions is not None:
            return int(snapshot.pending_submissions > 0)
        last_start = snapshot.last_task_started_s
        return int(
            last_start is not None
            and 0 <= state.now_s - last_start < snapshot.window_s * self.grace_windows
        )


class RefillReserve:
    """Admit when one optional call leaves a sufficiently safe quota balance."""

    def __init__(
        self, demand, spill_limit, *, own_only=False, decision_charge_s=None, arrivals=None
    ):
        self.demand = demand
        if not 0 <= spill_limit <= 1:
            raise ValueError("spill_limit must be in [0, 1]")
        self.spill_limit = spill_limit
        if decision_charge_s is not None:
            nonnegative(decision_charge_s, "decision_charge_s")
        self.decision_charge_s = decision_charge_s
        self.own_only = own_only
        self.arrivals = arrivals
        self.overhead_s = 0.0
        self.last_decision = {}

    def admit(self, state):
        start = time.perf_counter()
        snapshot = state.snapshot
        if snapshot is None or state.queued_required or state.quota_remaining < 1:
            self.overhead_s = 0.0
            self.last_decision = {}
            return False
        horizon = (
            FixedWindowQuota(snapshot.capacity, snapshot.window_s).next_refill(state.now_s)
            - state.now_s
        )
        reserved = self.arrivals.slots(state) if self.arrivals is not None else 0
        remaining = state.quota_remaining - reserved
        risk = self.spill_risk(state, horizon, remaining) if remaining > 0 else 1.0
        elapsed = time.perf_counter() - start
        self.overhead_s = elapsed if self.decision_charge_s is None else self.decision_charge_s
        self.last_decision = {
            "spill_probability": risk,
            "seconds_to_refill": horizon,
            "decision_wall_s": elapsed,
        }
        if self.arrivals is not None:
            self.last_decision["arrival_reserve_slots"] = reserved
        return remaining > 0 and risk <= self.spill_limit

    def spill_risk(self, state, horizon, remaining):
        distribution = {0: 1.0}
        for agent in state.snapshot.agents:
            if self.own_only and agent.task_id != state.task_id:
                continue
            updated = defaultdict(float)
            for demand, probability in self.demand.counts(
                agent, horizon, now_s=state.now_s
            ).items():
                for count, weight in distribution.items():
                    updated[min(remaining, count + demand)] += weight * probability
            distribution = updated
        return distribution.get(remaining, 0.0)
