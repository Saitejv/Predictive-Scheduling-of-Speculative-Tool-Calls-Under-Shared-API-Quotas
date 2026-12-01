"""Baseline admission policies; required calls always retain FIFO priority."""

from typing import Protocol

from .models import Observation


class Policy(Protocol):
    def admit(self, state: Observation) -> bool: ...


class NoSpeculation:
    def admit(self, state: Observation) -> bool:
        return False


class FixedReserve:
    def __init__(self, reserve: int = 1):
        if isinstance(reserve, bool) or not isinstance(reserve, int) or reserve < 0:
            raise ValueError("reserve must be a nonnegative integer")
        self.reserve = reserve

    def admit(self, state: Observation) -> bool:
        return state.queued_required == 0 and state.quota_remaining > self.reserve


class CurrentCapacity(FixedReserve):
    """Lightweight current-capacity baseline, not a reproduction of PASTE."""

    def __init__(self):
        super().__init__(reserve=0)


class UsageForecastReserve:
    """Reserve observed required-call rate times time remaining in this window."""

    def __init__(self, minimum=0):
        if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 0:
            raise ValueError("minimum must be a nonnegative integer")
        self.minimum = minimum
        self.last_decision = {}

    def admit(self, state):
        import math

        from .quota import FixedWindowQuota

        if state.snapshot is None:
            return False
        window = state.snapshot.window_s
        history = state.snapshot.recent_required_s
        lookback = min(window, max(state.now_s, 1e-9))
        rate = sum(t >= state.now_s - window for t in history) / lookback
        remaining_s = (
            FixedWindowQuota(state.snapshot.capacity, window).next_refill(state.now_s) - state.now_s
        )
        reserve = max(self.minimum, math.ceil(rate * remaining_s))
        self.last_decision = {"forecast_reserve": reserve}
        return state.queued_required == 0 and state.quota_remaining > reserve


class QuotaGuard:
    """Non-predictive shared-quota admission via instantaneous slack and observed contention.

    Avoids workload demand forecasting: reserves capacity for active reachable peers
    over the remaining fraction of the current refill window, applies AIMD backoff on
    observed quota saturation or required-queue stalls, and enforces an extra margin
    for secondary candidate ranks.
    """

    def __init__(self, min_reserve: int = 0):
        if isinstance(min_reserve, bool) or not isinstance(min_reserve, int) or min_reserve < 0:
            raise ValueError("min_reserve must be a nonnegative integer")
        self.min_reserve = min_reserve
        self.pressure = 1.0
        self.last_window: int | None = None
        self.saw_saturation = False
        self.spec_in_window = 0
        self.last_decision: dict = {}

    def observe_wait(self, wait_s: float) -> None:
        """Record an observed required-call quota wait in the active window."""
        if wait_s >= 0.001:
            self.saw_saturation = True

    def _sync_window(self, capacity: int, window_s: float, now_s: float):
        from .quota import FixedWindowQuota

        quota = FixedWindowQuota(capacity, window_s)
        quota._advance(now_s)
        widx = quota.window_index
        if self.last_window is None:
            self.last_window = widx
        elif widx > self.last_window:
            if self.saw_saturation:
                self.pressure = min(float(capacity), max(self.pressure + 0.5, self.pressure * 1.5))
            elif self.spec_in_window > 0:
                self.pressure = max(0.5, self.pressure - 0.25)
            elif self.pressure > 1.0:
                # Relax backoff when a clean window passed with zero speculation admitted.
                self.pressure = max(1.0, self.pressure * 0.75 - 0.25)
            self.last_window = widx
            self.saw_saturation = False
            self.spec_in_window = 0
        return quota

    def _evaluate(
        self, state: Observation, *, rank: int = 1, dry_run: bool = False
    ) -> tuple[bool, dict]:
        import math

        snap = state.snapshot
        if snap is None or state.queued_required > 0 or state.quota_remaining < 1:
            return False, {}
        quota = self._sync_window(snap.capacity, snap.window_s, state.now_s)
        widx = quota.window_index

        next_refill = quota.next_refill(state.now_s)
        rem_s = next_refill - state.now_s
        f_rem = rem_s / snap.window_s

        latest_finish: dict[str, float] = {}
        for execution in snap.executions:
            if execution.finish_s > latest_finish.get(execution.task_id, 0.0):
                latest_finish[execution.task_id] = execution.finish_s

        reachable_peers = 0
        reachable_all = 0
        for agent in snap.agents:
            can_reach = (
                agent.phase != "running"
                or latest_finish.get(agent.task_id, state.now_s) < next_refill
            )
            if can_reach:
                reachable_all += 1
                if agent.task_id != state.task_id:
                    reachable_peers += 1

        if not any(agent.task_id != state.task_id for agent in snap.agents):
            ok = state.quota_remaining > self.min_reserve
            if ok and not dry_run:
                self.spec_in_window += 1
            return ok, {
                "reserve": self.min_reserve,
                "pressure": self.pressure,
                "rank": rank,
            }

        win_start = widx * snap.window_s
        refill_burst = sum(1 for t in snap.recent_required_s if win_start <= t <= win_start + 0.05)
        active_workers = len(snap.agents)
        saturated_now = refill_burst >= max(2, min(snap.capacity, active_workers)) or (
            state.quota_remaining <= 1 and f_rem > 0.15
        )
        if not dry_run and saturated_now:
            self.saw_saturation = True

        saturated = self.saw_saturation or saturated_now
        active_pressure = max(self.pressure, 2.0) if saturated else self.pressure
        peer_reserve = math.ceil(reachable_peers * f_rem * active_pressure)
        active_floor = min(snap.capacity - 1, reachable_all) if f_rem > 0.2 else 0
        pace_reserve = (
            math.floor(snap.capacity * f_rem) if (saturated or self.pressure > 1.0) else 0
        )
        min_guard = self.min_reserve
        if active_pressure >= 2.0:
            min_guard = max(min_guard, min(snap.capacity, reachable_peers))
        reserve = max(min_guard, active_floor, peer_reserve, pace_reserve)
        rank_margin = 0 if rank <= 1 else max(2, snap.capacity // 4) * (rank - 1)
        ok = state.quota_remaining > reserve + rank_margin
        if ok and not dry_run:
            self.spec_in_window += 1
        return ok, {
            "reserve": reserve,
            "rank_margin": rank_margin,
            "pressure": round(active_pressure, 3),
            "f_rem": round(f_rem, 4),
            "reachable_peers": reachable_peers,
            "saturated": self.saw_saturation,
        }

    def admit_width(self, state: Observation, requested_width: int, *, eta_s: float = 0.6) -> int:
        """Select speculative generation width from instantaneous quota state."""
        if requested_width < 1 or state.snapshot is None:
            return 0
        snap = state.snapshot
        quota = self._sync_window(snap.capacity, snap.window_s, state.now_s)
        rem_s = quota.next_refill(state.now_s) - state.now_s
        rank1_ok, _ = self._evaluate(state, rank=1, dry_run=True)
        if rank1_ok:
            admitted = 1
            for rank in range(2, requested_width + 1):
                if self._evaluate(state, rank=rank, dry_run=True)[0]:
                    admitted = rank
                else:
                    break
            return admitted
        if rem_s <= eta_s + 0.25 and state.queued_required <= snap.capacity:
            return 1
        return 0

    def admit(self, state: Observation, *, rank: int = 1) -> bool:
        ok, detail = self._evaluate(state, rank=rank, dry_run=False)
        self.last_decision = detail
        return ok
