"""Estimate Search demand before the next refill from observed worker progress."""

import time
from bisect import bisect_left
from collections import Counter, defaultdict

from .quota import FixedWindowQuota


class RefillDemand:
    """Empirical no-queue demand trajectories fitted on development paths."""

    def __init__(self, tapes, tool_duration_s=None):
        self.rows = defaultdict(list)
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

    def counts(self, agent, horizon):
        age = agent.observed_at_s - agent.phase_since_s
        rows = self.rows.get((agent.completed_calls, agent.phase), ())
        surviving = [offsets for duration, offsets in rows if duration >= age]
        counts = Counter(bisect_left(offsets, age + horizon) for offsets in surviving)
        if not counts:
            # Sparse deep/slow states: retain one slot when demand is unknown.
            counts[1] = 1
        total = sum(counts.values())
        return {count: n / total for count, n in counts.items()}


class RefillReserve:
    """Admit when one optional call leaves a sufficiently safe quota balance."""

    def __init__(self, demand, spill_limit, *, own_only=False):
        self.demand = demand
        self.spill_limit = spill_limit
        self.own_only = own_only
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
        remaining = state.quota_remaining
        distribution = {0: 1.0}
        for agent in snapshot.agents:
            if self.own_only and agent.task_id != state.task_id:
                continue
            updated = defaultdict(float)
            for demand, probability in self.demand.counts(agent, horizon).items():
                for count, weight in distribution.items():
                    updated[min(remaining, count + demand)] += weight * probability
            distribution = updated
        risk = distribution.get(remaining, 0.0)
        self.overhead_s = time.perf_counter() - start
        self.last_decision = {"spill_probability": risk, "seconds_to_refill": horizon}
        return risk <= self.spill_limit
