import asyncio
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from quota_spec.adapters import MockSystemOnePredictor
from quota_spec.capture_audit import audit
from quota_spec.context_engine import ContextCoordinator, ForecastCache, SharedSearch
from quota_spec.hotpot_runtime import MockSearch
from quota_spec.multi_agent import ObservedEvents, parser, run
from quota_spec.prediction import Forecast


class History:
    def predict(self, state, agent):
        return Forecast(0.95, 1, (0.01,), (0.03,), 0)


class ContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_quota_guard_adapts_on_observed_wait_and_enforces_rank_margin(self):
        from quota_spec.models import AgentState, Call, KnownExecution, Observation, Snapshot
        from quota_spec.policies import QuotaGuard

        guard = QuotaGuard()
        owner = AgentState("a", 0.5, 0, "thinking", 0.0)
        peer_thinking = AgentState("b", 0.5, 0, "thinking", 0.0)
        peer_slow = AgentState("c", 0.5, 0, "running", 0.0)
        # Peer c's running Search finishes at 4.0s (beyond 3.0s refill) -> not reachable in window 0.
        snap = Snapshot(
            6,
            3.0,
            (owner, peer_thinking, peer_slow),
            executions=(KnownExecution("c", Call.search("slow"), 4.0),),
        )
        state = Observation(0.5, "a", 0, Call.search("q"), 3, 0, snap)
        self.assertTrue(guard.admit(state, rank=1))
        self.assertFalse(guard.admit(state, rank=2))

        # Observed required-queue wait in window 0 triggers AIMD tightening in window 1.
        guard.observe_wait(0.4)
        next_win = Observation(
            3.2,
            "a",
            0,
            Call.search("q"),
            2,
            0,
            Snapshot(
                6,
                3.0,
                (
                    AgentState("a", 3.2, 0, "thinking", 3.0),
                    AgentState("b", 3.2, 0, "thinking", 3.0),
                ),
            ),
        )
        self.assertFalse(guard.admit(next_win, rank=1))

        # Microsecond lock-entry jitter without queueing must not trigger saturation.
        guard.observe_wait(5e-6)
        self.assertFalse(guard.saw_saturation)
        _, qc = self.setup_engine(capacity=6, window_s=3.0, policy="quota_guard")
        await qc.acquire_required("a", "first")
        self.assertIsNotNone(qc.quota_guard)
        self.assertFalse(qc.quota_guard.saw_saturation)
        required = [e for e in qc.events.rows if e["event"] == "quota_claimed"]
        self.assertEqual(required[-1]["wait_s"], 0.0)

        # Clean window relaxes pressure smoothly even without prior speculation.
        guard.pressure = 3.0
        guard.saw_saturation = False
        clean_win = Observation(
            6.2,
            "a",
            0,
            Call.search("q"),
            6,
            0,
            Snapshot(
                6,
                3.0,
                (
                    AgentState("a", 6.2, 0, "thinking", 6.0),
                    AgentState("b", 6.2, 0, "thinking", 6.0),
                ),
            ),
        )
        self.assertTrue(guard.admit(clean_win, rank=1))
        self.assertLess(guard.pressure, 3.0)

        # Pre-generation width gate skips mid-window calls during saturation, allows near refill.
        blocked = Observation(
            6.5,
            "a",
            0,
            Call.search("q"),
            1,
            0,
            Snapshot(
                6,
                3.0,
                (
                    AgentState("a", 6.5, 0, "thinking", 6.0),
                    AgentState("b", 6.5, 0, "thinking", 6.0),
                ),
            ),
        )
        self.assertEqual(guard.admit_width(blocked, 2, eta_s=0.6), 0)
        near_refill = Observation(
            8.4,
            "a",
            0,
            Call.search("q"),
            1,
            0,
            Snapshot(
                6,
                3.0,
                (
                    AgentState("a", 8.4, 0, "thinking", 8.0),
                    AgentState("b", 8.4, 0, "thinking", 8.0),
                ),
            ),
        )
        self.assertEqual(guard.admit_width(near_refill, 2, eta_s=0.6), 1)

    async def test_targeted_quota_planner_with_slack_guard_passes_audit_and_rejects_tampering(self):
        from quota_spec.live_context_audit import audit as context_audit

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "run"
            args = parser().parse_args(
                [
                    "--backend",
                    "mock",
                    "--agents",
                    "2",
                    "--count",
                    "2",
                    "--policy",
                    "slack_guard",
                    "--speculation-planner",
                    "targeted_quota",
                    "--width",
                    "1",
                    "--capacity",
                    "12",
                    "--window-s",
                    "3",
                    "--output",
                    str(root),
                ]
            )
            with patch.object(socket.socket, "connect", side_effect=AssertionError("Network")):
                result = await run(args)
                checked = context_audit(root)
            self.assertEqual(result["optional_failures"], 0)
            self.assertGreater(checked["speculation_planner_contexts_checked"], 0)
            events = [json.loads(s) for s in (root / "events.jsonl").read_text().splitlines()]
            changed = next(e for e in events if e["event"] == "speculation_planner_context")
            changed["quota"]["remaining"] = 99
            (root / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
            with self.assertRaisesRegex(ValueError, "Simplified planner quota context"):
                context_audit(root)

    async def test_direct_planner_with_quota_guard_passes_audit_and_rejects_tampering(self):
        from quota_spec.live_context_audit import audit as context_audit

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "run"
            args = parser().parse_args(
                [
                    "--backend",
                    "mock",
                    "--agents",
                    "2",
                    "--count",
                    "2",
                    "--policy",
                    "quota_guard",
                    "--speculation-planner",
                    "direct",
                    "--width",
                    "2",
                    "--capacity",
                    "12",
                    "--window-s",
                    "3",
                    "--output",
                    str(root),
                ]
            )
            with patch.object(socket.socket, "connect", side_effect=AssertionError("Network")):
                result = await run(args)
                checked = context_audit(root)
            self.assertEqual(result["optional_failures"], 0)
            self.assertGreater(checked["speculation_planner_contexts_checked"], 0)
            events = [json.loads(s) for s in (root / "events.jsonl").read_text().splitlines()]
            changed = next(e for e in events if e["event"] == "speculation_planner_context")
            changed["quota"] = {"remaining_calls": 5}
            (root / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
            with self.assertRaisesRegex(ValueError, "Blind/direct planner"):
                context_audit(root)

    async def test_direct_quota_planner_passes_audit_and_rejects_tampered_remaining(self):
        from quota_spec.live_context_audit import audit as context_audit

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "run"
            args = parser().parse_args(
                [
                    "--backend",
                    "mock",
                    "--agents",
                    "2",
                    "--count",
                    "2",
                    "--policy",
                    "quota_guard",
                    "--speculation-planner",
                    "direct_quota",
                    "--width",
                    "2",
                    "--capacity",
                    "12",
                    "--window-s",
                    "3",
                    "--output",
                    str(root),
                ]
            )
            with patch.object(socket.socket, "connect", side_effect=AssertionError("Network")):
                result = await run(args)
                checked = context_audit(root)
            self.assertEqual(result["optional_failures"], 0)
            self.assertGreater(checked["speculation_planner_contexts_checked"], 0)
            events = [json.loads(s) for s in (root / "events.jsonl").read_text().splitlines()]
            changed = next(e for e in events if e["event"] == "speculation_planner_context")
            changed["quota"]["remaining"] = 99
            (root / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
            with self.assertRaisesRegex(ValueError, "Simplified planner quota context"):
                context_audit(root)

    async def test_usage_reserve_rechecks_new_demand_before_claim(self):
        now = 0.0
        events = ObservedEvents(clock=lambda: now)
        coordinator = ContextCoordinator(events, capacity=3, window_s=3, policy="usage_reserve")
        events.coordinator = coordinator
        events.emit("episode_started", episode="a", question="Test")
        now = 3.5
        self.assertTrue(await coordinator.admit_candidate("a", "draft", lambda: True))
        for i in range(4):
            events.emit("required_action", episode="a", action=f"Search[required {i}]")
        self.assertFalse(coordinator.claim_candidate("a", "draft"))
        self.assertFalse(await coordinator.admit_candidate("a", "draft", lambda: True))
        self.assertEqual(coordinator.quota.remaining(now), 3)
        self.assertEqual(coordinator.decisions[-1]["detail"]["forecast_reserve"], 4)
        now = 6.6
        self.assertTrue(await coordinator.admit_candidate("a", "draft", lambda: True))
        # A live clock advances on every read. Quota checks and consumption for
        # one claim must still use the same timestamp.
        ticks = iter((6.61, 6.62, 6.63))
        events.clock = lambda: next(ticks)
        self.assertTrue(coordinator.claim_candidate("a", "draft"))
        self.assertEqual(coordinator.quota.remaining(6.64), 2)

    async def test_offered_search_demand_counts_cache_hits_without_double_counting_misses(self):
        events, c = self.setup_engine(policy="current_capacity")
        events.emit("required_action", episode="a", action="Search[first]", step=1)
        await c.acquire_required("a", "first")
        events.emit("tool_observed", episode="a", step=1, observation="Real result")
        events.emit("required_action", episode="a", action="Search[cached]", step=2)
        # A hit delivers a real result without entering the required API queue.
        events.emit("tool_observed", episode="a", step=2, observation="Cached real result")
        context = c.speculation_context("a")
        self.assertEqual(context["required_calls_in_current_window"], 2)
        self.assertEqual(context["remaining_calls"], 11)
        self.assertEqual(context["queued_required_calls"], 0)

    async def test_team_planner_uses_observed_peers_and_audit_rejects_fabricated_intent(self):
        from quota_spec.live_context_audit import audit as context_audit

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "run"
            args = parser().parse_args(
                [
                    "--backend",
                    "mock",
                    "--agents",
                    "2",
                    "--count",
                    "2",
                    "--policy",
                    "current_capacity",
                    "--speculation-planner",
                    "quota_team",
                    "--capacity",
                    "8",
                    "--window-s",
                    "3",
                    "--output",
                    str(root),
                ]
            )
            with patch.object(socket.socket, "connect", side_effect=AssertionError("Network")):
                result = await run(args)
                checked = context_audit(root)
            self.assertEqual(result["optional_failures"], 0)
            self.assertGreater(checked["speculation_planner_contexts_checked"], 0)
            events = [json.loads(s) for s in (root / "events.jsonl").read_text().splitlines()]
            changed = next(
                e
                for e in events
                if e["event"] == "speculation_planner_context"
                and e["quota"]["observed_peers"]["workers"]
            )
            changed["quota"]["observed_peers"]["workers"][0]["last_returned_actor_intent"] = (
                "Future invented action"
            )
            (root / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
            with self.assertRaisesRegex(ValueError, "Peer context differs"):
                context_audit(root)

    def setup_engine(self, **kwargs):
        events = ObservedEvents()
        c = ContextCoordinator(events, **kwargs)
        events.coordinator = c
        events.emit("episode_started", episode="a", question="Only observed question")
        return events, c

    async def test_required_fifo_and_atomic_optional_claims(self):
        events, c = self.setup_engine(capacity=1, window_s=0.04, policy="current_capacity")
        self.assertTrue(c.claim_candidate("a", "optional"))
        self.assertFalse(c.claim_candidate("a", "other"))
        first = asyncio.create_task(c.acquire_required("a", "first"))
        second = asyncio.create_task(c.acquire_required("b", "second"))
        await asyncio.sleep(0.005)
        self.assertFalse(c.claim_candidate("a", "wrong"))
        await asyncio.gather(first, second)
        claims = [e for e in events.rows if e["event"] == "quota_claimed"]
        self.assertEqual([e["query"] for e in claims], ["optional", "first", "second"])
        self.assertEqual([e["window_index"] for e in claims], [0, 1, 2])

    async def test_candidate_retained_until_refill_but_expires_at_answer(self):
        _, c = self.setup_engine(capacity=1, window_s=0.04, policy="current_capacity")
        c.claim_candidate("a", "one")
        pending = asyncio.create_task(c.admit_candidate("a", "two", lambda: True))
        await asyncio.sleep(0.005)
        self.assertFalse(pending.done())
        self.assertTrue(await pending)
        self.assertTrue(c.claim_candidate("a", "two"))
        valid = True
        late = asyncio.create_task(c.admit_candidate("a", "three", lambda: valid))
        valid = False
        self.assertFalse(await late)

    async def test_snapshot_has_only_observed_progress_and_no_optional_result(self):
        events, c = self.setup_engine(policy="current_capacity")
        events.emit("required_action", episode="a", action="Search[known]", step=1)
        state = c.observation("a", "candidate")
        self.assertEqual(state.snapshot.agents[0].result_excerpt, "")
        self.assertEqual(len(state.snapshot.agents[0].history), 1)
        context = c.speculation_context("a")
        self.assertEqual(context["remaining_calls"], 12)
        self.assertEqual(context["active_workers"], 1)
        self.assertEqual(context["other_active_workers"], 0)
        self.assertTrue(c.claim_candidate("a", "new query"))
        self.assertEqual(c.speculation_context("a")["remaining_calls"], 11)
        self.assertLessEqual(context["seconds_to_refill"], context["refill_period_s"])
        events.emit(
            "tool_observed",
            episode="a",
            action="Search[known]",
            step=1,
            observation="real observation",
            done=False,
        )
        self.assertEqual(
            c.observation("a", "candidate").snapshot.agents[0].result_excerpt, "real observation"
        )
        search = SharedSearch(MockSearch(events), c)
        self.assertTrue(c.claim_candidate("a", "optional"))
        await search.search("optional", "a", 2, True)
        self.assertEqual(c.agents["a"].result_excerpt, "real observation")
        self.assertEqual(c.agents["a"].completed_calls, 1)

    async def test_cached_demand_singleflight_is_bounded_and_audited(self):
        _, c = self.setup_engine()
        cache = ForecastCache(
            lambda: MockSystemOnePredictor(
                History(), input_usd_per_million=0, output_usd_per_million=0
            ),
            max_requests=1,
        )
        state = c.observation("a", "candidate")
        with patch.object(socket.socket, "connect", side_effect=AssertionError("Network")):
            values = await asyncio.gather(*(cache.forecast(state, c.agents["a"]) for _ in range(4)))
        self.assertEqual(len(values), 4)
        self.assertEqual(cache.requests, 1)
        self.assertEqual(cache.hits, 3)
        self.assertEqual(
            cache.records[0]["input"]["candidate"]["arguments_json"],
            json.dumps({"query": "candidate"}, sort_keys=True),
        )
        self.assertNotIn("reference_answer", str(cache.records))
        self.assertEqual(cache.reserved, 0)
        with self.assertRaises(ValueError):
            await cache.forecast(c.observation("a", "different"), c.agents["a"])

    async def test_context_modes_retain_exact_declared_inputs(self):
        _, c = self.setup_engine()
        for mode in ("task", "history", "progress", "no_history", "no_progress"):
            cache = ForecastCache(
                lambda: MockSystemOnePredictor(
                    History(), context=mode, input_usd_per_million=0, output_usd_per_million=0
                ),
                mode=mode,
            )
            await cache.forecast(c.observation("a", "candidate"), c.agents["a"])
            context = cache.records[0]["input"]
            self.assertEqual("history" in context, mode in ("history", "progress", "no_progress"))
            self.assertEqual("phase" in context, mode in ("progress", "no_history"))
            self.assertEqual(
                "excerpt" in context, mode in ("progress", "no_history", "no_progress")
            )
            self.assertEqual(cache.records[0]["context"], mode)

    async def test_context_changes_reject_late_decision_without_spending_quota(self):
        events, c = self.setup_engine(history=History())

        class Slow:
            async def forecast(self, state, agent):
                await asyncio.sleep(0.01)
                events.emit(
                    "tool_observed",
                    episode="a",
                    step=state.completed_calls + 1,
                    observation="fresh",
                    action="Lookup[x]",
                    done=False,
                )
                return History().predict(state, agent)

        c.forecasts = Slow()
        self.assertFalse(await c.admit_candidate("a", "draft", lambda: True))
        self.assertEqual(c.decisions[-1]["reason"], "context_changed")
        self.assertEqual(c.quota.used, 0)

    async def test_failed_forecast_fails_closed_and_required_work_continues(self):
        events, c = self.setup_engine(history=History())

        class Broken:
            async def forecast(self, state, agent):
                raise ValueError("provider failed")

        c.forecasts = Broken()
        self.assertFalse(await c.admit_candidate("a", "draft", lambda: True))
        result = await SharedSearch(MockSearch(events), c).search("real", "a", 1)
        self.assertIn("obs", result)
        self.assertEqual(c.decisions[-1]["reason"], "forecast_failed")
        self.assertEqual(c.quota.used, 1)

    async def test_cancelled_required_queue_does_not_deadlock_next_request(self):
        _, c = self.setup_engine(capacity=1, window_s=0.04, policy="current_capacity")
        c.claim_candidate("a", "one")
        first = asyncio.create_task(c.acquire_required("a", "cancel"))
        second = asyncio.create_task(c.acquire_required("b", "keep"))
        await asyncio.sleep(0.005)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        await asyncio.wait_for(second, 0.2)
        self.assertFalse(c.queue)

    async def test_live_full_rule_protects_other_agent_with_identical_forecasts(self):
        decisions = []
        inputs = []
        for policy in ("jev_full", "jev_own"):
            events, c = self.setup_engine(capacity=1, window_s=10, policy=policy)
            events.emit("episode_started", episode="b", question="Other observed question")

            class Fixed:
                async def forecast(self, state, agent):
                    inputs.append((policy, agent.task_id))
                    return Forecast(1, 1, (4 if agent.task_id == "a" else 2,), (1,), 0)

            c.forecasts = Fixed()
            decisions.append(await c.admit_candidate("a", "q", lambda: True))
        self.assertEqual(decisions, [False, True])
        self.assertEqual(
            inputs, [("jev_full", "a"), ("jev_full", "b"), ("jev_own", "a"), ("jev_own", "b")]
        )

    async def test_final_claim_rejects_sibling_approval_on_old_quota_ledger(self):
        _, c = self.setup_engine(capacity=3, policy="history_full", history=History())
        self.assertTrue(await c.admit_candidate("a", "one", lambda: True))
        self.assertTrue(await c.admit_candidate("a", "two", lambda: True))
        self.assertTrue(c.claim_candidate("a", "one"))
        self.assertFalse(c.claim_candidate("a", "two"))
        self.assertEqual(c.quota.used, 1)

    async def test_forecast_budget_reserves_concurrent_requests_and_drains_cancelled_waiter(self):
        import time

        class Slow(MockSystemOnePredictor):
            def predict(self, state, agent):
                time.sleep(0.02)
                return super().predict(state, agent)

        _, c = self.setup_engine()
        cache = ForecastCache(
            lambda: Slow(History(), input_usd_per_million=0, output_usd_per_million=0),
            max_usd=0.015,
            request_reserve_usd=0.01,
        )
        one = asyncio.create_task(cache.forecast(c.observation("a", "one"), c.agents["a"]))
        await asyncio.sleep(0.005)
        with self.assertRaises(ValueError):
            await cache.forecast(c.observation("a", "two"), c.agents["a"])
        one.cancel()
        await asyncio.gather(one, return_exceptions=True)
        self.assertEqual(cache.requests, 1)
        self.assertEqual(len(cache.records), 1)
        self.assertEqual(cache.reserved, 0)
        self.assertFalse(cache.inflight)

    async def test_multiagent_runtime_runs_real_orchestration_without_network(self):
        with tempfile.TemporaryDirectory() as temp:
            args = parser().parse_args(
                [
                    "--backend",
                    "mock",
                    "--agents",
                    "4",
                    "--count",
                    "8",
                    "--capacity",
                    "100",
                    "--window-s",
                    ".12",
                    "--output",
                    str(Path(temp) / "run"),
                ]
            )
            with patch.object(socket.socket, "connect", side_effect=AssertionError("Network")):
                result = await run(args)
                checked = audit(args.output)
                self.assertEqual(checked["episodes"], 8)
            self.assertEqual(result["tasks"], 8)
            self.assertLess(result["batch_started_at_s"], 0.02)
            self.assertEqual(result["max_active_agents"], 4)
            self.assertTrue(result["quota_valid"])
            self.assertEqual(result["optional_failures"], 0)
            self.assertEqual(result["forecasts"]["failures"], 0)
            self.assertIsNone(result["em"])
            self.assertGreater(result["forecasts"]["requests"], 0)

    async def test_quota_planner_live_audit_rejects_invented_remaining_capacity(self):
        from quota_spec.live_context_audit import audit as context_audit

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "run"
            args = parser().parse_args(
                [
                    "--backend",
                    "mock",
                    "--agents",
                    "2",
                    "--count",
                    "2",
                    "--policy",
                    "current_capacity",
                    "--speculation-planner",
                    "quota",
                    "--capacity",
                    "8",
                    "--window-s",
                    "3",
                    "--output",
                    str(root),
                ]
            )
            with patch.object(socket.socket, "connect", side_effect=AssertionError("Network")):
                result = await run(args)
                checked = context_audit(root)
            self.assertEqual(result["forecasts"]["requests"], 0)
            self.assertEqual(result["optional_failures"], 0)
            self.assertGreater(checked["speculation_planner_contexts_checked"], 0)
            with patch(
                "quota_spec.quota_speculation.planner_prompt",
                side_effect=AssertionError("Current prompt must not audit old evidence"),
            ):
                context_audit(root)
            events = [json.loads(s) for s in (root / "events.jsonl").read_text().splitlines()]
            changed = next(e for e in events if e["event"] == "speculation_planner_context")
            changed["quota"]["remaining_calls"] += 1
            (root / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
            with self.assertRaisesRegex(ValueError, "Planner quota context"):
                context_audit(root)

            snapshot = root / "source-snapshot" / "quota_speculation.py"
            snapshot.write_text(snapshot.read_text() + "\n# tampered\n")
            with self.assertRaisesRegex(ValueError, "source hash mismatch"):
                context_audit(root)


if __name__ == "__main__":
    unittest.main()
