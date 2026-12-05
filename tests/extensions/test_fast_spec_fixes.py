import asyncio
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from quota_spec.context_engine import ContextCoordinator
from quota_spec.frozen_replay import FrozenReplay
from quota_spec.live_context_audit import audit as context_audit
from quota_spec.models import AgentState, Call, KnownExecution, Observation, Snapshot
from quota_spec.multi_agent import ObservedEvents, parser, run
from quota_spec.policies import NoSpeculation, SlackGuard
from quota_spec.quota_speculation import (
    TARGETED_MARKER,
    direct_thought_comparison_prompt,
    parse_queries,
    targeted_prompt,
    targeted_quota_prompt,
)


class FastSpecFixesTests(unittest.IsolatedAsyncioTestCase):
    def test_non_guard_live_policies_gate_drafts_before_inference(self):
        now = 0.0
        for policy in (
            "current_capacity",
            "fixed_reserve",
            "usage_reserve",
            "history_full",
            "jev_full",
            "jev_own",
        ):
            with self.subTest(policy=policy):
                now = 0.0
                events = ObservedEvents(clock=lambda: now)
                coordinator = ContextCoordinator(events, capacity=6, window_s=3.0, policy=policy)
                events.coordinator = coordinator
                events.emit("episode_started", episode="a", question="Q")
                self.assertEqual(coordinator.optional_generation_width("a", 2), 2)
                for _ in range(6):
                    self.assertTrue(coordinator.quota.consume(now))
                self.assertEqual(coordinator.optional_generation_width("a", 2), 0)
                now = 2.9
                self.assertEqual(coordinator.optional_generation_width("a", 2), 1)

    def test_generated_search_uses_first_upcoming_duration_for_repeated_title(self):
        def provider(state, step, *, context):
            queries = ["Alpha"] if context["target_step"] == 1 else []
            return {"queries": queries, "latency_s": 0.1}

        def search(duration):
            return {
                "tool": "search",
                "query": "Alpha",
                "action": "Search[Alpha]",
                "actor_duration_s": 1.0,
                "tool_duration_s": duration,
                "observed_excerpt": "",
                "window": None,
            }

        tape = {"task_id": "a", "question": "Q", "answer": "A", "steps": [search(2), search(7)]}
        run = FrozenReplay(
            [tape],
            10,
            3,
            step0_generation=True,
            generation_provider=provider,
            speculative_duration_s=9,
            requested_width=1,
        ).run(SlackGuard())
        started, finished = [
            event["time_s"]
            for event in run["events"]
            if event["event"] in {"search_started", "search_finished"} and event["speculative"]
        ]
        self.assertAlmostEqual(finished - started, 2.0)

    def test_matched_direct_prompts_change_only_the_current_thought(self):
        args = ("", "Question: Q\n", 2, 2, "Search[Alpha]", ["Search[Alpha]"])
        baseline = direct_thought_comparison_prompt(*args)
        with_thought = direct_thought_comparison_prompt(
            *args, in_flight_thought="Check Alpha first."
        )
        self.assertIn("Return no guess if the next title depends on a search result", baseline)
        self.assertIn("propose up to 2 distinct", baseline)
        self.assertEqual(
            with_thought.replace("In-flight Thought 1: Check Alpha first.\n", "", 1),
            baseline,
        )

    def test_slack_guard_bounds_required_only_pressure_and_enforces_rank_margin(self):
        guard = SlackGuard()
        owner = AgentState("a", 0.5, 0, "thinking", 0.0)
        peer_thinking = AgentState("b", 0.5, 0, "thinking", 0.0)
        peer_slow = AgentState("c", 0.5, 0, "running", 0.0)
        snap = Snapshot(
            6,
            3.0,
            (owner, peer_thinking, peer_slow),
            executions=(KnownExecution("c", Call.search("slow"), 4.0),),
        )
        state = Observation(0.5, "a", 0, Call.search("q"), 4, 0, snap)
        self.assertTrue(guard.admit(state, rank=1))
        self.assertFalse(guard.admit(state, rank=2))

        # Required-only saturation without speculation in window does not explode pressure to capacity.
        guard_req = SlackGuard()
        for w in range(1, 10):
            guard_req.observe_wait(0.3)
            _ = guard_req.admit(
                Observation(
                    w * 3.0 + 0.1,
                    "a",
                    0,
                    Call.search("q"),
                    12,
                    0,
                    Snapshot(12, 3.0, (AgentState("a", w * 3.0 + 0.1, 0, "thinking", w * 3.0),)),
                ),
                rank=1,
            )
            self.assertEqual(guard_req.spec_in_window, 0)
        self.assertLessEqual(guard_req.pressure, guard_req.req_only_cap)

        # Speculation-blamed saturation tightens up to pressure_cap (not capacity=12).
        guard_spec = SlackGuard()
        for w in range(10):
            guard_spec.record_speculative_dispatch(w)
            guard_spec.observe_wait(0.3)
        guard_spec._sync_window(12, 3.0, 30.1)
        self.assertEqual(guard_spec.pressure, guard_spec.pressure_cap)

    def test_slack_guard_admit_width_allows_step0_and_blocks_deep_queue_near_refill(self):
        guard = SlackGuard()
        snap_step0 = Snapshot(
            12,
            3.0,
            (
                AgentState("a", 2.0, 0, "thinking", 2.0),
                AgentState("b", 2.0, 0, "running", 1.5),
            ),
        )
        # Step 0 near end of window with small queue -> width 1 allowed
        self.assertEqual(
            guard.admit_width(Observation(2.0, "a", 0, Call.search("q"), 1, 0, snap_step0), 2),
            1,
        )
        # Deep required queue near refill -> width 0 (avoid wasted draft LLM call)
        self.assertEqual(
            guard.admit_width(Observation(2.8, "a", 1, Call.search("q"), 0, 8, snap_step0), 2),
            0,
        )

    async def test_targeted_quota_planner_with_slack_guard_passes_audit_and_rejects_tampering(self):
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

    async def test_context_coordinator_slack_guard_retries_across_refill_when_valid(self):
        now = 0.0
        events = ObservedEvents(clock=lambda: now)
        c = ContextCoordinator(events, capacity=6, window_s=0.1, policy="slack_guard")
        events.coordinator = c
        events.emit("episode_started", episode="a", question="Q1")
        events.emit("episode_started", episode="b", question="Q2")
        events.emit("episode_started", episode="c", question="Q3")
        # Leave 2 remaining at t=0.01 (rem_s=0.09 -> reserve >= 2 -> initially rejected, succeeds after refill)
        c.quota.consume(0.01)
        c.quota.consume(0.01)
        c.quota.consume(0.01)
        c.quota.consume(0.01)
        now = 0.02

        async def advance_clock():
            nonlocal now
            await asyncio.sleep(0.02)
            now = 0.11
            c._pulse_optional()

        task = asyncio.create_task(advance_clock())
        admitted = await c.admit_candidate("a", "Early query", lambda: True)
        await task
        self.assertTrue(admitted)
        self.assertEqual(c.slack_guard.spec_in_window, 0)
        self.assertTrue(c.claim_candidate("a", "Early query"))
        self.assertFalse(c.claim_candidate("a", "Early query"))
        self.assertEqual(c.slack_guard.spec_in_window, 1)

    def test_frozen_replay_step0_generation_charges_latency_and_cost(self):
        tape = {
            "task_id": "t1",
            "question": "Q",
            "answer": "ans",
            "steps": [
                {
                    "action": "Search[First]",
                    "tool": "search",
                    "query": "First",
                    "thought": "Need First then Second",
                    "actor_duration_s": 0.5,
                    "tool_duration_s": 0.8,
                    "observed_excerpt": "Obs1",
                    "window": None,
                },
                {
                    "action": "Search[Second]",
                    "tool": "search",
                    "query": "Second",
                    "thought": "Need Second",
                    "actor_duration_s": 0.5,
                    "tool_duration_s": 0.8,
                    "observed_excerpt": "Obs2",
                    "window": None,
                },
                {
                    "action": "Finish[ans]",
                    "tool": "finish",
                    "query": "ans",
                    "actor_duration_s": 0.1,
                    "tool_duration_s": 0.0,
                    "window": None,
                },
            ],
        }

        requested_windows = []

        def provider(state, step, *, context=None):
            requested_windows.append(context["target_step"])
            if context["target_step"] == 1:
                return {"queries": ["First"], "latency_s": 0.2, "cost_usd": 0.0005}
            if context["target_step"] == 2:
                return {"queries": ["Second"], "latency_s": 0.2, "cost_usd": 0.0005}
            return {"queries": [], "latency_s": 0.1, "cost_usd": 0.0002}

        base = FrozenReplay([tape], 100, 30, max_active_agents=1).run(NoSpeculation())
        replay = FrozenReplay(
            [tape],
            100,
            30,
            max_active_agents=1,
            generation_provider=provider,
            speculative_duration_s=0.8,
            step0_generation=True,
            pre_gate=True,
            requested_width=1,
            generate_on_reuse=True,
            max_candidate_age=7,
            suppress_known_calls=True,
            revalidate_reset=True,
            generation_trigger="request",
            retry_candidates=True,
            release_on_answer=True,
        )
        guard = SlackGuard()
        spec = replay.run(guard)
        # Step 0 hides 0.3s of Step 1 search (0.8 - (0.5 - 0.2) = 0.5 remaining), Step 1 hides 0.3s of Step 2!
        self.assertLess(spec["metrics"]["mean_completion_s"], base["metrics"]["mean_completion_s"])
        self.assertEqual(spec["metrics"]["cache_hits"], 2)
        self.assertAlmostEqual(spec["metrics"]["draft_cost_usd"], 0.0012, places=6)
        self.assertEqual(spec["metrics"]["draft_calls"], 3)
        self.assertEqual(spec["metrics"]["draft_abstained"], 1)
        self.assertEqual(guard.spec_in_window, spec["metrics"]["speculative_calls"])

        requested_windows.clear()
        restricted = replay.run(SlackGuard(), generation_windows={("t1", 0), ("t1", 2)})
        self.assertEqual(requested_windows, [1, 3])
        self.assertEqual(restricted["metrics"]["draft_calls"], 2)
        self.assertEqual(restricted["metrics"]["draft_abstained"], 1)

    def test_targeted_prompts_include_thought_and_parse_abstention(self):
        p1 = targeted_prompt(
            "Question: Q\n",
            step=2,
            width=1,
            in_flight="Search[Alpha]",
            in_flight_thought="Now check Beta",
            seen=["Search[Alpha]"],
        )
        self.assertTrue(p1.startswith(TARGETED_MARKER))
        self.assertIn("In-flight Thought 1: Now check Beta", p1)
        self.assertIn('Already searched or prefetched (do not repeat): ["Search[Alpha]"]', p1)
        p2 = targeted_quota_prompt(
            "Question: Q\n",
            step=1,
            width=1,
            in_flight=None,
            in_flight_thought=None,
            seen=[],
            quota={
                "remaining": 8,
                "capacity": 12,
                "refill_s": 2.1,
                "other_workers": 7,
                "contention": "high",
            },
        )
        self.assertIn("contention=high", p2)
        self.assertIn("Initial planning before Step 1 action.", p2)
        self.assertEqual(parse_queries('{"queries":[]}', 1), [])
        self.assertEqual(parse_queries('{"queries":["Alpha","Beta"]}', 1), ["Search[Alpha]"])


if __name__ == "__main__":
    unittest.main()
