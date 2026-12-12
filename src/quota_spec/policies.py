"""Baseline admission policies; required calls always retain FIFO priority."""

from typing import Protocol

from .models import Observation
from .quota import FixedWindowQuota


class Policy(Protocol):
    def admit(self, state: Observation) -> bool: ...


def quota_draft_width(state, requested_width, *, reserve=0, eta_s=0.6):
    """Check quota headroom before paying for a candidate-independent draft."""
    if requested_width < 1 or state.queued_required:
        return 0
    available = state.quota_remaining - reserve
    if available > 0:
        return min(requested_width, available)
    snap = state.snapshot
    if snap is not None and snap.capacity > reserve:
        refill = FixedWindowQuota(snap.capacity, snap.window_s).next_refill(state.now_s)
        if refill - state.now_s <= eta_s + 0.25:
            return 1
    return 0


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

    def admit_width(self, state, requested_width, *, eta_s=0.6):
        return quota_draft_width(state, requested_width, reserve=self.reserve, eta_s=eta_s)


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

    def _reserve(self, state):
        import math

        window = state.snapshot.window_s
        history = state.snapshot.recent_required_s
        lookback = min(window, max(state.now_s, 1e-9))
        rate = sum(t >= state.now_s - window for t in history) / lookback
        remaining_s = (
            FixedWindowQuota(state.snapshot.capacity, window).next_refill(state.now_s) - state.now_s
        )
        return max(self.minimum, math.ceil(rate * remaining_s))

    def admit_width(self, state, requested_width, *, eta_s=0.6):
        if state.snapshot is None:
            return 0
        return quota_draft_width(state, requested_width, reserve=self._reserve(state), eta_s=eta_s)

    def admit(self, state):
        if state.snapshot is None:
            return False
        reserve = self._reserve(state)
        self.last_decision = {"forecast_reserve": reserve}
        return state.queued_required == 0 and state.quota_remaining > reserve


class QuotaGuard:
    """Non-predictive 3-rule shared-quota admission gate.

    Avoids workload demand forecasting:
    1. Yield immediately whenever required work is queued or quota is exhausted.
    2. Reserve ceil(reachable_peers * f_rem * backoff) plus a rank margin for candidate 2+.
    3. Adjust backoff via AIMD from observed required-call quota waits across windows.
    """

    def __init__(self, min_reserve: int = 0):
        if isinstance(min_reserve, bool) or not isinstance(min_reserve, int) or min_reserve < 0:
            raise ValueError("min_reserve must be a nonnegative integer")
        self.min_reserve = min_reserve
        self.reset_feedback()

    def reset_feedback(self):
        """Start an independent replay group with its own quota clock."""
        self.pressure = 1.0
        self.last_window: int | None = None
        self.saw_saturation = False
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
            self.pressure = (
                min(float(capacity), max(self.pressure + 0.5, self.pressure * 1.5))
                if self.saw_saturation
                else max(0.75, self.pressure - 0.25)
            )
            self.last_window = widx
            self.saw_saturation = False
        return quota

    def _evaluate(self, state: Observation, *, rank: int = 1) -> tuple[bool, dict]:
        import math

        snap = state.snapshot
        if snap is None or state.queued_required > 0 or state.quota_remaining < 1:
            return False, {}
        quota = self._sync_window(snap.capacity, snap.window_s, state.now_s)
        next_refill = quota.next_refill(state.now_s)
        f_rem = (next_refill - state.now_s) / snap.window_s

        latest_finish: dict[str, float] = {}
        for execution in snap.executions:
            if execution.finish_s > latest_finish.get(execution.task_id, 0.0):
                latest_finish[execution.task_id] = execution.finish_s

        reachable_peers = sum(
            1
            for agent in snap.agents
            if agent.task_id != state.task_id
            and (
                agent.phase != "running"
                or latest_finish.get(agent.task_id, state.now_s) < next_refill
            )
        )
        active_pressure = max(self.pressure, 2.0) if self.saw_saturation else self.pressure
        peer_reserve = math.ceil(reachable_peers * f_rem * active_pressure)
        reserve = max(self.min_reserve, peer_reserve)
        rank_margin = 0 if rank <= 1 else max(2, snap.capacity // 4) * (rank - 1)
        ok = state.quota_remaining > reserve + rank_margin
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
        rank1_ok, _ = self._evaluate(state, rank=1)
        if rank1_ok:
            admitted = 1
            for rank in range(2, requested_width + 1):
                if self._evaluate(state, rank=rank)[0]:
                    admitted = rank
                else:
                    break
            return admitted
        if rem_s <= eta_s + 0.25 and state.queued_required <= snap.capacity:
            return 1
        return 0

    def admit(self, state: Observation, *, rank: int = 1) -> bool:
        ok, detail = self._evaluate(state, rank=rank)
        self.last_decision = detail
        return ok


class SlackGuard:
    """Blame-aware, rate-blended shared-quota guard.

    Fixes QuotaGuard's runaway AIMD lockout under natural required-call saturation
    while protecting required calls from late-window or low-value speculative bursts:
    1. Yield immediately whenever required work is queued or quota is exhausted.
    2. Escalate AIMD backoff aggressively only when saturation occurred in a window
       with speculative launches, and cap pressure so end-of-window slack stays usable.
    3. Blend bounded peer headroom with observed empirical required arrival rate,
       enforcing strict rank margins for rank >= 2.
    """

    def __init__(
        self,
        min_reserve: int = 0,
        *,
        init_pressure: float = 1.5,
        pressure_cap: float = 2.5,
        req_only_cap: float = 1.75,
    ):
        if isinstance(min_reserve, bool) or not isinstance(min_reserve, int) or min_reserve < 0:
            raise ValueError("min_reserve must be a nonnegative integer")
        self.min_reserve = min_reserve
        self.pressure_cap = float(pressure_cap)
        self.req_only_cap = float(req_only_cap)
        self.init_pressure = float(init_pressure)
        self.reset_feedback()

    def reset_feedback(self):
        """Clear window state without discarding configured pressure limits."""
        self.pressure = self.init_pressure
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
        self._advance_window(quota.window_index)
        return quota

    def _advance_window(self, widx: int) -> None:
        if self.last_window is None:
            self.last_window = widx
        elif widx > self.last_window:
            if self.saw_saturation and self.spec_in_window > 0:
                self.pressure = min(
                    self.pressure_cap, max(self.pressure + 0.35, self.pressure * 1.35)
                )
            elif self.saw_saturation:
                # Baseline required-only bursts should tighten modestly without locking out slack.
                self.pressure = min(self.req_only_cap, max(self.pressure, 1.25))
            else:
                self.pressure = max(0.75, self.pressure - 0.25)
            self.last_window = widx
            self.saw_saturation = False
            self.spec_in_window = 0

    def record_speculative_dispatch(self, window_index: int) -> None:
        """Count a speculative search after it spends quota."""
        self._advance_window(window_index)
        self.spec_in_window += 1

    def _evaluate(self, state: Observation, *, rank: int = 1) -> tuple[bool, dict]:
        import math

        snap = state.snapshot
        if snap is None or state.queued_required > 0 or state.quota_remaining < 1:
            return False, {}
        quota = self._sync_window(snap.capacity, snap.window_s, state.now_s)
        next_refill = quota.next_refill(state.now_s)
        rem_s = next_refill - state.now_s
        f_rem = rem_s / snap.window_s

        latest_finish: dict[str, float] = {}
        for execution in snap.executions:
            if execution.finish_s > latest_finish.get(execution.task_id, 0.0):
                latest_finish[execution.task_id] = execution.finish_s

        reachable_peers = sum(
            1
            for agent in snap.agents
            if agent.task_id != state.task_id
            and (
                agent.phase != "running"
                or latest_finish.get(agent.task_id, state.now_s) < next_refill
            )
        )
        lookback = min(snap.window_s, max(state.now_s, 1e-9))
        rate = sum(t >= state.now_s - snap.window_s for t in snap.recent_required_s) / lookback
        rate_reserve = rate * rem_s

        active_pressure = (
            min(self.pressure_cap, max(self.pressure, 1.5))
            if self.saw_saturation
            else self.pressure
        )
        peer_est = reachable_peers * f_rem * active_pressure
        reserve = max(
            self.min_reserve, math.ceil(0.5 * peer_est + 0.5 * max(peer_est, rate_reserve))
        )
        rank_margin = 0 if rank <= 1 else max(2, math.ceil(snap.capacity * 0.4)) * (rank - 1)
        ok = state.quota_remaining > reserve + rank_margin
        return ok, {
            "reserve": reserve,
            "rank_margin": rank_margin,
            "rate_reserve": round(rate_reserve, 3),
            "pressure": round(active_pressure, 3),
            "f_rem": round(f_rem, 4),
            "reachable_peers": reachable_peers,
            "saturated": self.saw_saturation,
        }

    def admit_width(self, state: Observation, requested_width: int, *, eta_s: float = 0.6) -> int:
        """Select speculative generation width from headroom, refill proximity, and step phase."""
        if requested_width < 1 or state.snapshot is None:
            return 0
        snap = state.snapshot
        quota = self._sync_window(snap.capacity, snap.window_s, state.now_s)
        rem_s = quota.next_refill(state.now_s) - state.now_s
        rank1_ok, _ = self._evaluate(state, rank=1)
        if rank1_ok:
            admitted = 1
            if not self.saw_saturation and (
                len(snap.agents) <= 4 or state.quota_remaining >= snap.capacity // 2
            ):
                for rank in range(2, requested_width + 1):
                    if self._evaluate(state, rank=rank)[0]:
                        admitted = rank
                    else:
                        break
            return admitted
        queue_limit = max(1, snap.capacity // 3)
        if state.queued_required <= queue_limit:
            owner = next((a for a in snap.agents if a.task_id == state.task_id), None)
            if owner is not None and owner.completed_calls == 0 and owner.phase == "thinking":
                if rem_s <= 1.25 or (not self.saw_saturation and self.pressure <= 1.5):
                    return 1
            if rem_s <= eta_s + 0.25:
                return 1
        return 0

    def admit(self, state: Observation, *, rank: int = 1) -> bool:
        ok, detail = self._evaluate(state, rank=rank)
        self.last_decision = detail
        return ok
