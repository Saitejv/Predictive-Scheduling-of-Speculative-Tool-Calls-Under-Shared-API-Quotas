import asyncio
import importlib.util
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from quota_spec.hotpot_runtime import (
    Events,
    LiveChat,
    MockChat,
    MockSearch,
    Runtime,
    paired_summary,
)
from quota_spec.paper import REVISION, load_upstream


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[2] / "data/raw/speculative-action" / REVISION
        if not (root / "upstream.json").exists() or any(
            importlib.util.find_spec(m) is None for m in ("gymnasium", "pandas", "requests", "bs4")
        ):
            self.skipTest("Prepare pinned upstream and install paper extras")

        class NoSync:
            def __init__(self, **kw):
                pass

            def call(self, *a, **kw):
                raise AssertionError("Unexpected synchronous inference")

        self.module = load_upstream(root, NoSync)
        self.events = Events()

    async def episode(self, chat=None, search=None, mode="speculative"):
        runtime = Runtime(
            self.module,
            chat or MockChat(),
            search or MockSearch(self.events),
            self.events,
            "Examples\n",
        )
        with (
            patch.object(
                socket.socket, "connect", side_effect=AssertionError("Unexpected network")
            ),
            patch.object(
                socket.socket, "connect_ex", side_effect=AssertionError("Unexpected network")
            ),
        ):
            return await runtime.episode(1, "Fixture?", "mock answer", mode, "mock")

    async def test_step_limit_forces_empty_answer_only_after_budget(self):
        runtime = Runtime(
            self.module, MockChat(), MockSearch(self.events), self.events, "Examples", max_steps=2
        )
        row = await runtime.episode(1, "Fixture?", "mock answer", "sequential", "mock")
        self.assertIsNone(row["failure"])
        self.assertEqual(len(row["trajectory"]), 2)
        self.assertTrue(row["forced_finish"])
        self.assertEqual(row["answer"], "")
        with self.assertRaises(ValueError):
            Runtime(
                self.module,
                MockChat(),
                MockSearch(self.events),
                self.events,
                "Examples",
                max_steps=0,
            )

    async def test_failed_actor_is_not_a_step_limit(self):
        class BrokenChat(MockChat):
            async def call(self, prompt, role, episode, step):
                if step == 2:
                    raise RuntimeError("Failed after first action")
                return await super().call(prompt, role, episode, step)

        row = await self.episode(chat=BrokenChat(), mode="sequential")
        self.assertIsNotNone(row["failure"])
        self.assertEqual(len(row["trajectory"]), 1)
        self.assertFalse(row["forced_finish"])

    async def test_live_generation_budget_uses_progress_without_changing_authoritative_actions(
        self,
    ):
        roles = []

        class DraftLookup(MockChat):
            async def call(self, prompt, role, episode, step):
                roles.append(role)
                if role == "speculative_actor":
                    return f"Thought {step}: Need a local lookup.\nAction {step}: Lookup[keyword]"
                return await super().call(prompt, role, episode, step)

        sequential = await self.episode(mode="sequential")
        runtime = Runtime(
            self.module,
            DraftLookup(),
            MockSearch(self.events),
            self.events,
            "Examples\n",
            max_generation_step=1,
        )
        result = await runtime.episode(1, "Fixture?", "mock answer", "speculative", "mock")
        self.assertEqual(roles.count("observation_speculator"), 1)
        self.assertEqual(roles.count("speculative_actor"), 1)
        self.assertEqual(result["generation_windows_suppressed"], 1)
        self.assertEqual(result["answer"], sequential["answer"])
        self.assertEqual(
            [s["action"] for s in result["trajectory"]],
            [s["action"] for s in sequential["trajectory"]],
        )

    async def test_real_concurrency_exact_reuse_and_authoritative_lookup(self):
        sequential = await self.episode(mode="sequential")
        speculative = await self.episode()
        self.assertIsNone(speculative["failure"])
        self.assertEqual(speculative["cache_hits"], 1)
        self.assertEqual(speculative["prefetches"], 3)
        self.assertEqual(speculative["unused_prefetches"], 2)
        self.assertEqual(
            [r["action"] for r in sequential["trajectory"]],
            [r["action"] for r in speculative["trajectory"]],
        )
        self.assertEqual(
            sequential["trajectory"][2]["observation"], speculative["trajectory"][2]["observation"]
        )
        events = [r for r in self.events.rows if r.get("episode") == "1:speculative"]
        launched = next(
            r for r in events if r["event"] == "prefetch_launched" and r["query"] == "Mock second"
        )
        required = next(r for r in events if r["event"] == "required_action" and r["step"] == 2)
        first_done = next(r for r in events if r["event"] == "search_finished" and r["step"] == 1)
        self.assertLess(launched["time_s"], required["time_s"])
        self.assertLess(launched["time_s"], first_done["time_s"])
        self.assertGreaterEqual(speculative["resource_s"], speculative["completion_s"])
        self.assertIsNone(speculative["em"])
        summary = paired_summary([sequential, speculative], [])
        self.assertFalse(summary["live_execution"])
        self.assertEqual(summary["paired"]["identical_action_pairs"], 1)

    async def test_direct_planner_skips_observation_speculator_and_launches_rank_order(self):
        from quota_spec.context_engine import ContextCoordinator, SharedSearch
        from quota_spec.multi_agent import ObservedEvents

        roles = []
        admit_ranks = []

        class DirectOrderChat(MockChat):
            async def call(self, prompt, role, episode, step):
                roles.append(role)
                if role == "speculative_actor":
                    return json.dumps(
                        {"queries": ["Mock second", "Mock other"] if step == 1 else []}
                    )
                if role == "actor":
                    await asyncio.sleep(0.015)
                return await super().call(prompt, role, episode, step)

        events = ObservedEvents()
        coordinator = ContextCoordinator(events, capacity=12, window_s=3, policy="quota_guard")
        events.coordinator = coordinator
        orig_admit = coordinator.admit_candidate

        async def tracked_admit(episode, query, valid, *, rank=1):
            admit_ranks.append((query, rank))
            return await orig_admit(episode, query, valid, rank=rank)

        coordinator.admit_candidate = tracked_admit
        runtime = Runtime(
            self.module,
            DirectOrderChat(),
            SharedSearch(MockSearch(events), coordinator),
            events,
            "Examples\nNow answer the question. Start with the thought always.",
            coordinator=coordinator,
            speculative_width=2,
            speculation_planner="direct",
        )
        self.assertEqual(runtime.direct_examples, "Examples")
        with (
            patch.object(
                socket.socket, "connect", side_effect=AssertionError("Unexpected network")
            ),
            patch.object(
                socket.socket, "connect_ex", side_effect=AssertionError("Unexpected network")
            ),
        ):
            result = await runtime.episode(1, "Fixture?", "mock answer", "speculative", "mock")
        self.assertIsNone(result["failure"])
        self.assertEqual(roles.count("observation_speculator"), 0)
        self.assertGreater(roles.count("speculative_actor"), 0)
        self.assertGreaterEqual(result["cache_hits"], 1)
        self.assertEqual(admit_ranks[:2], [("Mock second", 1), ("Mock other", 2)])

    async def test_direct_planner_suppresses_generation_when_quota_guard_saturated(self):
        from quota_spec.context_engine import ContextCoordinator, SharedSearch
        from quota_spec.multi_agent import ObservedEvents

        spec_calls = 0

        class CountingDirectChat(MockChat):
            async def call(self, prompt, role, episode, step):
                nonlocal spec_calls
                if role == "speculative_actor":
                    spec_calls += 1
                    return '{"queries":["Unused"]}'
                return await super().call(prompt, role, episode, step)

        events = ObservedEvents()
        coordinator = ContextCoordinator(events, capacity=4, window_s=30.0, policy="quota_guard")
        events.coordinator = coordinator
        # Two active peers protect the two remaining slots. The mock actor can
        # still issue both required searches without sleeping through a refill.
        for peer in ("peer1", "peer2"):
            events.emit("episode_started", episode=peer, question="Peer?")
            coordinator.quota.consume(0.0)
        runtime = Runtime(
            self.module,
            CountingDirectChat(),
            SharedSearch(MockSearch(events), coordinator),
            events,
            "Examples\n",
            coordinator=coordinator,
            speculative_width=2,
            speculation_planner="direct",
        )
        with (
            patch.object(
                socket.socket, "connect", side_effect=AssertionError("Unexpected network")
            ),
            patch.object(
                socket.socket, "connect_ex", side_effect=AssertionError("Unexpected network")
            ),
        ):
            result = await runtime.episode(1, "Fixture?", "mock answer", "speculative", "mock")
        self.assertIsNone(result["failure"])
        self.assertEqual(spec_calls, 0)
        self.assertGreater(result["generation_windows_suppressed"], 0)

    async def test_quota_context_only_reaches_speculative_actor_and_allows_skip(self):
        from quota_spec.context_engine import ContextCoordinator
        from quota_spec.quota_speculation import MARKER

        prompts = []

        class SkippingPlanner(MockChat):
            async def call(self, prompt, role, episode, step):
                prompts.append((role, prompt))
                if role == "speculative_actor":
                    return '{"queries":[]}'
                return await super().call(prompt, role, episode, step)

        legacy = MockChat()
        expected = []

        class RecordingActor(MockChat):
            async def call(self, prompt, role, episode, step):
                if role == "actor":
                    expected.append(prompt)
                return await legacy.call(prompt, role, episode, step)

        await self.episode(chat=RecordingActor(), mode="sequential")
        coordinator = ContextCoordinator(self.events, policy="current_capacity")
        runtime = Runtime(
            self.module,
            SkippingPlanner(),
            MockSearch(self.events),
            self.events,
            "Examples\n",
            coordinator=coordinator,
            speculation_planner="quota",
        )
        result = await runtime.episode(1, "Fixture?", "mock answer", "speculative", "mock")
        self.assertIsNone(result["failure"])
        self.assertEqual(result["optional_failures"], 0)
        self.assertEqual(result["prefetches"], 0)
        self.assertEqual([p for role, p in prompts if role == "actor"], expected)
        drafts = [p for role, p in prompts if role == "speculative_actor"]
        self.assertTrue(drafts)
        self.assertTrue(all(MARKER in p and '"remaining_calls"' in p for p in drafts))
        self.assertTrue(all(MARKER not in p for role, p in prompts if role != "speculative_actor"))

    async def test_late_observation_never_blocks_answer_and_launches_nothing(self):
        class SlowObservation(MockChat):
            async def call(self, prompt, role, episode, step):
                if role == "observation_speculator":
                    await asyncio.sleep(0.15)
                return await super().call(prompt, role, episode, step)

        result = await self.episode(SlowObservation())
        self.assertEqual(result["prefetches"], 0)
        self.assertEqual(result["late_windows"], 2)
        self.assertGreater(result["drain_s"], 0.05)
        self.assertEqual(result["answer"], "mock answer")

    async def test_late_speculative_actor_is_drained_without_launching_searches(self):
        class SlowBranch(MockChat):
            async def call(self, prompt, role, episode, step):
                if role == "speculative_actor":
                    await asyncio.sleep(0.15)
                return await super().call(prompt, role, episode, step)

        result = await self.episode(SlowBranch())
        self.assertEqual(result["prefetches"], 0)
        self.assertEqual(result["late_windows"], 2)
        self.assertGreater(result["drain_s"], 0.05)

    async def test_case_different_arguments_cannot_reuse_cache(self):
        class DifferentCase(MockChat):
            async def call(self, prompt, role, episode, step):
                content = await super().call(prompt, role, episode, step)
                return (
                    content.replace("Mock second", "MOCK SECOND")
                    if role == "speculative_actor"
                    else content
                )

        result = await self.episode(DifferentCase())
        self.assertEqual(result["cache_hits"], 0)
        self.assertEqual(result["answer"], "mock answer")

    async def test_hypothetical_lookup_and_finish_cannot_change_real_state(self):
        class Poison(MockChat):
            async def call(self, prompt, role, episode, step):
                if role == "speculative_actor":
                    return f"Thought {step}: Ignore reality.\nAction {step}: Finish[poison], Lookup[poison]"
                return await super().call(prompt, role, episode, step)

        result = await self.episode(Poison())
        self.assertEqual(result["prefetches"], 0)
        self.assertEqual(result["answer"], "mock answer")
        self.assertIn("keyword", result["trajectory"][2]["observation"])

    async def test_failed_prefetch_falls_back_to_required_search_and_is_counted(self):
        events = self.events

        class FailingPrefetch(MockSearch):
            async def search(self, query, episode, step, speculative=False):
                if speculative and query == "Mock second":
                    raise ValueError("Optional tool failure")
                return await super().search(query, episode, step, speculative)

        result = await self.episode(search=FailingPrefetch(events))
        self.assertIsNone(result["failure"])
        self.assertEqual(result["optional_failures"], 1)
        self.assertEqual(result["cache_hits"], 0)

    def test_failed_exact_page_search_keeps_previous_lookup_state(self):
        env = self.module.environment.WikiEnv("unused")
        env.page, env.lookup_keyword, env.lookup_cnt = "Real page.", "Real", 2
        env.lookup_list = ["First.", "Second.", "Third."]
        Runtime.apply_search(
            env, {"page": None, "obs": "Similar pages.", "result_titles": ["Alternative"]}
        )
        self.assertEqual(env.page, "Real page.")
        self.assertEqual(env.lookup_cnt, 2)
        self.assertEqual(env.lookup_keyword, "Real")
        self.assertEqual(env.obs, "Similar pages.")


class LiveBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_reservations_prevent_overspending_and_keep_costs(self):
        try:
            import httpx
        except ImportError:
            self.skipTest("Install live extras")
        seen = []

        async def handler(request):
            seen.append(request)
            await asyncio.sleep(0.02)
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "Search[fixture]"}}],
                    "usage": {"cost": 0.0001},
                },
            )

        with tempfile.TemporaryDirectory() as out:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                chat = LiveChat(
                    client,
                    "secret-fixture",
                    {"fixture": {"prompt": "0", "completion": "0.000001"}},
                    Path(out),
                    Events(),
                    0.0015,
                    10,
                    "fixture",
                    "fixture",
                )
                result = await asyncio.gather(
                    chat.call("p", "actor", "a", 1),
                    chat.call("p", "actor", "a", 1),
                    return_exceptions=True,
                )
                self.assertEqual(sum(isinstance(r, RuntimeError) for r in result), 1)
                self.assertEqual(len(seen), 1)
                self.assertAlmostEqual(chat.spent, 0.0001)
                self.assertAlmostEqual(chat.reserved, 0)
                self.assertNotIn("secret-fixture", (Path(out) / "requests.jsonl").read_text())

    async def test_unknown_billed_cost_blocks_subsequent_requests(self):
        try:
            import httpx
        except ImportError:
            self.skipTest("Install live extras")

        async def handler(request):
            return httpx.Response(
                200, json={"choices": [{"message": {"content": "Search[x]"}}], "usage": {}}
            )

        with tempfile.TemporaryDirectory() as out:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                chat = LiveChat(
                    client,
                    "fixture",
                    {"fixture": {"prompt": "0", "completion": "0"}},
                    Path(out),
                    Events(),
                    1,
                    10,
                    "fixture",
                    "fixture",
                )
                await chat.call("p", "actor", "a", 1)
                with self.assertRaises(RuntimeError):
                    await chat.call("p", "actor", "a", 2)
                self.assertEqual(chat.requests, 1)
                self.assertTrue(chat.unknown)
                self.assertIsNone(
                    json.loads((Path(out) / "inference.jsonl").read_text())["cost_usd"]
                )


if __name__ == "__main__":
    unittest.main()
