import asyncio
import importlib.util
import json
import threading
import unittest
from unittest.mock import patch

from quota_spec.admission import AdmissionConfig, PredictiveAdmission
from quota_spec.benchmark import PROFILES, guess_metrics, study_groups
from quota_spec.gateway import Gateway
from quota_spec.models import AgentState, Call, Step, Task
from quota_spec.policies import CurrentCapacity, NoSpeculation
from quota_spec.prediction import Forecast
from quota_spec.qa import HTTPQA, displayed_queries, parse_indexed_action, run_agent
from quota_spec.replay import Replay
from quota_spec.search import qa_candidate_query, query_menu, tokens


def dispatches(result):
    return [event for event in result.events if event["event"] == "call_started"]


class GuessTests(unittest.TestCase):
    def test_ranker_uses_question_and_prefers_unsearched_title(self):
        question = "Who founded Oxford University after leaving Cambridge?"
        self.assertEqual(
            qa_candidate_query(question, [], "ranked"),
            "Who founded Oxford University after leaving Cambridge",
        )
        history = [
            {
                "query": "oxford university",
                "results": [
                    {"title": "Oxford University"},
                    {"title": "University Press"},
                    {"title": "Cambridge"},
                ],
            }
        ]
        self.assertEqual(qa_candidate_query(question, history, "ranked"), "Cambridge")
        self.assertEqual(qa_candidate_query(question, history, "legacy"), "Oxford University")

    def test_ranker_abstains_if_recent_titles_are_unrelated(self):
        history = [{"query": "Boston", "results": [{"title": "International trade"}]}]
        self.assertIsNone(qa_candidate_query("Who founded Boston?", history, "ranked"))

    def test_entity_guesser_uses_visible_names_and_abstains_without_names(self):
        self.assertEqual(qa_candidate_query("Who directed The Matrix?", [], "entity"), "The Matrix")
        self.assertEqual(
            qa_candidate_query('Who wrote "the silent guest"?', [], "entity"), "the silent guest"
        )
        self.assertIsNone(qa_candidate_query("Who wrote the song?", [], "entity"))

    def test_menu_shares_distinct_visible_queries_without_marking_the_guess(self):
        question = "Who wrote The Left Hand of Darkness?"
        guess = qa_candidate_query(question, [], "menu")
        self.assertEqual(guess, "Who wrote The Left Hand of Darkness")
        choices = displayed_queries(question, [])
        self.assertGreaterEqual(len(choices), 2)
        self.assertEqual(set(choices.values()), set(query_menu(question, [])))
        self.assertEqual(choices, displayed_queries(question, []))
        history = [{"query": "DARKNESS left hand", "results": [{"title": "Left Hand Darkness"}]}]
        used_terms = set(tokens(history[0]["query"]))
        self.assertTrue(all(set(tokens(q)) != used_terms for q in query_menu(question, history)))

    def test_index_parser_keeps_the_model_choice_and_answer_distinct(self):
        choices = {"A": "Oxford", "B": "Cambridge"}
        self.assertEqual(
            parse_indexed_action("SEARCH: B", choices),
            {"action": "search", "query": "Cambridge"},
        )
        self.assertEqual(
            parse_indexed_action("ANSWER: B", choices),
            {"action": "answer", "answer": "B"},
        )
        with self.assertRaises(ValueError):
            parse_indexed_action("SEARCH: C", choices)
        with self.assertRaises(ValueError):
            parse_indexed_action("SEARCH: London", choices)

    def test_match_metrics_exclude_searches_already_in_cache(self):
        call = Call.search("Cambridge")
        task = Task("a", 0, (Step(1, call, 0.1, call, 0.1), Step(1, call, 0.1, call, 0.1)))
        result = guess_metrics((task,))
        self.assertEqual(result["exact_matches"], 2)
        self.assertEqual(result["new_exact_matches"], 1)
        self.assertEqual(result["repeated_required_searches"], 1)
        self.assertEqual(result["median_lead_s_for_new_matches"], 1)


class DelayedAdmission:
    overhead_s = 0.25
    last_decision = {"fixture": True}

    def admit(self, state):
        return True


class ReplayImprovementTests(unittest.TestCase):
    def test_arrival_control_keeps_the_deadline_budget(self):
        tasks = tuple(Task(str(i), 0, ()) for i in range(4))
        profiles = {profile[0]: profile for profile in PROFILES}
        (burst,) = study_groups(tasks, profiles["base"], 7)
        (staggered,) = study_groups(tasks, profiles["four_agent_staggered"], 7)
        self.assertEqual([t.task_id for t in burst], [t.task_id for t in staggered])
        self.assertEqual([t.arrival_s for t in burst], [0] * 4)
        self.assertEqual([round(t.arrival_s, 2) for t in staggered], [0, 0.1, 0.2, 0.3])
        for task in staggered:
            self.assertAlmostEqual(task.deadline_s - task.arrival_s, 1.6)

    def test_required_action_does_not_wait_for_its_own_forecast(self):
        call = Call.search("a")
        task = Task("a", 0, (Step(0.05, call, 0.01, call, 0.01),), deadline_s=0.12)
        old = Replay((task,), 1, 1).run(DelayedAdmission())
        new = Replay((task,), 1, 1, nonblocking_admission=True).run(DelayedAdmission())
        for event in dispatches(new):
            self.assertFalse(event["speculative"])
            self.assertEqual(event["time_s"], 0.05)
        self.assertEqual(len(dispatches(new)), 1)
        self.assertEqual(new.metrics["deadline_misses"], 0)
        self.assertEqual(old.metrics["deadline_misses"], 1)
        self.assertAlmostEqual(
            old.metrics["mean_completion_s"] - new.metrics["mean_completion_s"], 0.2
        )
        self.assertEqual(new.metrics["modeled_decision_overhead_s"], 0.25)
        self.assertTrue(next(e for e in new.events if e["event"] == "candidate_decided")["stale"])

    def test_delayed_prediction_and_required_readiness_tie_goes_to_required(self):
        call = Call.search("a")
        task = Task("a", 0, (Step(0.25, call, 0.01, call, 0.01),))
        result = Replay((task,), 1, 1, nonblocking_admission=True).run(DelayedAdmission())
        self.assertEqual(len(dispatches(result)), 1)
        self.assertFalse(dispatches(result)[0]["speculative"])
        self.assertEqual(result.metrics["reuse_hits"], 0)

    def test_queued_candidate_cannot_restart_prediction_after_answer(self):
        first = Task("a", 0, (), final_think_s=0.5, final_candidate=Call.search("a"))
        second = Task(
            "b",
            0,
            (),
            final_think_s=0.1,
            final_candidate=Call.search("b"),
            final_candidate_delay_s=0.01,
        )
        result = Replay((first, second), 1, 1, nonblocking_admission=True).run(DelayedAdmission())
        self.assertEqual(result.metrics["task_finish_s"]["b"], 0.1)
        self.assertEqual(result.metrics["modeled_decision_overhead_s"], 0.25)
        self.assertTrue(
            any(e["event"] == "candidate_skipped" and e["task_id"] == "b" for e in result.events)
        )

    def test_cancelled_tool_keeps_its_quota_charge_without_a_late_finish(self):
        first = Task(
            "a",
            0,
            (),
            final_think_s=0.05,
            final_candidate=Call.search("a"),
            final_candidate_duration_s=0.5,
        )
        second = Task("b", 0.06, (Step(0.04, Call.search("b"), 0.01),))
        result = Replay((first, second), 1, 1, nonblocking_admission=True).run(CurrentCapacity())
        self.assertEqual(
            [(e["task_id"], e["window_index"]) for e in dispatches(result)],
            [
                ("a", 0),
                ("b", 1),
            ],
        )
        self.assertEqual(result.metrics["unused_speculative_calls"], 1)
        self.assertTrue(any(e["event"] == "call_cancelled" for e in result.events))
        self.assertFalse(
            any(e["event"] == "call_finished" and e["task_id"] == "a" for e in result.events)
        )

    def test_cross_agent_rule_keeps_contention_costs_and_takes_good_guesses(self):
        class ControlledForecast:
            def predict(self, state, agent):
                delay = 4 if agent.task_id == "a" else 2
                return Forecast(1, 1, (delay,), (1,), 0)

        a = Call.search("a")
        tasks = (
            Task("a", 0, (Step(4, a, 1, a, 1),), deadline_s=11),
            Task("b", 0, (Step(2, Call.search("b"), 1),), deadline_s=5),
        )
        # Isolate system-wide gain from the risk filter, which has its own tests.
        cfg = AdmissionConfig(
            samples=4, overhead_s=0.001, horizon_s=12, epsilon=1, nonblocking_admission=True
        )
        forecasts = ControlledForecast()
        tight = Replay(tasks, 1, 10, nonblocking_admission=True)
        full = tight.run(PredictiveAdmission(forecasts, cfg))
        own = tight.run(PredictiveAdmission(forecasts, cfg, own_only=True))
        self.assertFalse(full.decisions["a", 0])
        self.assertTrue(own.decisions["a", 0])
        self.assertEqual(full.metrics["deadline_misses"], 0)
        self.assertEqual(own.metrics["deadline_misses"], 1)
        self.assertEqual(full.metrics["task_finish_s"]["b"], 3)
        self.assertEqual(own.metrics["task_finish_s"]["b"], 11)
        self.assertLess(full.metrics["mean_completion_s"], own.metrics["mean_completion_s"])
        self.assertTrue(all(e["quota_remaining"] == 0 for e in dispatches(full)))

        with_space = Replay(tasks, 2, 10, nonblocking_admission=True)
        base = with_space.run(NoSpeculation())
        useful = with_space.run(PredictiveAdmission(forecasts, cfg))
        self.assertTrue(useful.decisions["a", 0])
        self.assertEqual(useful.metrics["reuse_hits"], 1)
        self.assertEqual(useful.metrics["unused_speculative_calls"], 0)
        self.assertLess(useful.metrics["mean_completion_s"], base.metrics["mean_completion_s"])
        self.assertLess(useful.metrics["p95_completion_s"], base.metrics["p95_completion_s"])
        self.assertEqual(useful.metrics["deadline_misses"], base.metrics["deadline_misses"])


class LiveImprovementTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(importlib.util.find_spec("httpx"), "requires httpx")
    async def test_indexed_agent_dispatches_the_selected_query_in_live_gateway(self):
        import httpx

        question = "Who wrote The Left Hand of Darkness?"
        guess = qa_candidate_query(question, [], "menu")
        selected = []
        calls = []

        def respond(request):
            payload = json.loads(request.content)
            choices = json.loads(payload["messages"][-1]["content"]).get("queries")
            if choices:
                self.assertNotIn("candidate", json.loads(payload["messages"][-1]["content"]))
                label = next(k for k, query in choices.items() if query != guess)
                selected.append(choices[label])
                content = label
            else:
                content = "Ursula K. Le Guin"
            return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

        async def search(call):
            calls.append(call)
            return []

        gateway = Gateway(search, policy=NoSpeculation())
        with patch.dict(
            "os.environ", {"QA_ACTION_PROMPT": "indexed", "QA_FINAL_FORMAT": "plain"}, clear=True
        ):
            client = HTTPQA(
                url="http://localhost:1/v1/chat/completions",
                model="test-model",
                transport=httpx.MockTransport(respond),
            )
            try:
                outcome = await run_agent(
                    {"task_id": "a", "task_context": question},
                    gateway,
                    client,
                    max_calls=1,
                    candidate_generator="menu",
                    nonblocking_admission=True,
                )
            finally:
                await gateway.close()
        self.assertEqual(calls, [Call.search(selected[0])])
        self.assertNotEqual(selected[0], guess)
        self.assertEqual(outcome["answer"], "Ursula K. Le Guin")
        self.assertEqual([r["action_turn"] for r in client.records], [True, False])
        self.assertTrue(all(r["failure"] is None for r in client.records))

    async def test_agent_can_finish_before_a_blocked_prediction(self):
        started = threading.Event()
        release = threading.Event()

        class Slow:
            def admit(self, state):
                started.set()
                return release.wait(3)

        class Agent:
            async def decide(self, question, history, final=False):
                if final:
                    return {"action": "answer", "answer": "done"}
                if not await asyncio.to_thread(started.wait, 2):
                    raise AssertionError("Prediction never started")
                return {"action": "search", "query": question}

        async def search(call):
            return []

        gateway = Gateway(search, capacity=1, window_s=10, policy=Slow())
        try:
            result = await asyncio.wait_for(
                run_agent(
                    {"task_id": "a", "task_context": "a"},
                    gateway,
                    Agent(),
                    1,
                    nonblocking_admission=True,
                ),
                2.5,
            )
            self.assertEqual(result["answer"], "done")
            self.assertTrue(gateway.pending_candidates)
            self.assertFalse(any(e["event"] == "candidate_decided" for e in gateway.events))
        finally:
            release.set()
            await gateway.close()
        calls = [e for e in gateway.events if e["event"] == "call_started"]
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0]["speculative"])
        self.assertTrue(
            next(e for e in gateway.events if e["event"] == "candidate_decided")["stale"]
        )

    async def test_queued_guess_cannot_be_used_for_a_new_observation(self):
        calls = []

        class Policy:
            def admit(self, state):
                calls.append(state.candidate)
                return True

        async def search(call):
            return []

        gateway = Gateway(search, policy=Policy())
        try:
            async with gateway.prediction_lock:
                now = gateway.now()
                last = AgentState("a", now, 0, "thinking", now)
                await gateway.observe(last)
                gateway.submit_candidate(last, Call.search("old"))
                await gateway.finish_task("a")
                now = gateway.now()
                await gateway.observe(AgentState("a", now, 0, "thinking", now))
            await gateway.drain_candidates()
            self.assertEqual(calls, [])
            self.assertTrue(any(e["event"] == "candidate_skipped" for e in gateway.events))
        finally:
            await gateway.close()

    @unittest.skipUnless(importlib.util.find_spec("httpx"), "requires httpx")
    async def test_grounded_prompt_supplies_schema_without_a_sample_query_to_copy(self):
        import httpx

        prompts = []

        def respond(request):
            prompts.append(json.loads(request.content)["messages"][0]["content"])
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"action":"search","query":"Oxford"}'}}]
                },
            )

        for version in ("legacy", "grounded"):
            with patch.dict("os.environ", {"QA_ACTION_PROMPT": version}, clear=True):
                client = HTTPQA(
                    url="http://localhost:1/v1/chat/completions",
                    model="test-model",
                    transport=httpx.MockTransport(respond),
                )
                result = await client.decide("Who founded Oxford University?", [])
            self.assertEqual(result, {"action": "search", "query": "Oxford"})
        self.assertIn("exact search query", prompts[0])
        self.assertNotIn("exact search query", prompts[1])
        self.assertIn("Avoid repeating earlier queries", prompts[1])

    @unittest.skipUnless(importlib.util.find_spec("httpx"), "requires httpx")
    async def test_structured_retries_a_query_with_the_same_bm25_terms(self):
        import httpx

        replies = iter(("SEARCH: Oxford University!", "SEARCH: Cambridge University"))

        def respond(request):
            return httpx.Response(200, json={"choices": [{"message": {"content": next(replies)}}]})

        env = {"QA_ACTION_PROMPT": "structured", "QA_RECOVER_ACTIONS": "1"}
        with patch.dict("os.environ", env, clear=True):
            client = HTTPQA(
                url="http://localhost:1/v1/chat/completions",
                model="test-model",
                transport=httpx.MockTransport(respond),
            )
            result = await client.decide(
                "Who founded Cambridge?", [{"query": "University oxford", "results": []}]
            )
        self.assertEqual(result, {"action": "search", "query": "Cambridge University"})
        self.assertEqual(client.records[0]["action_issue"], "repeated_search")
        self.assertTrue(client.records[1]["action_retry"])
        self.assertFalse(client.records[1]["format_recovery"])

    @unittest.skipUnless(importlib.util.find_spec("httpx"), "requires httpx")
    async def test_structured_rejects_example_queries_and_bounds_recovery(self):
        import httpx

        replies = iter(
            (
                "SEARCH: exact search query",
                '{"action":"search","query":"Halcyon Bay public library"}',
                "ANSWER: 1892",
            )
        )

        def respond(request):
            return httpx.Response(200, json={"choices": [{"message": {"content": next(replies)}}]})

        env = {
            "QA_ACTION_PROMPT": "structured",
            "QA_RECOVER_ACTIONS": "1",
            "QA_FINAL_FORMAT": "plain",
        }
        with patch.dict("os.environ", env, clear=True):
            client = HTTPQA(
                url="http://localhost:1/v1/chat/completions",
                model="test-model",
                transport=httpx.MockTransport(respond),
            )
            result = await client.decide("When did it open?", [])
        self.assertEqual(result, {"action": "answer", "answer": "1892"})
        self.assertEqual(
            [r["action_issue"] for r in client.records[:2]], ["placeholder_search"] * 2
        )
        self.assertTrue(client.records[2]["format_recovery"])
        self.assertEqual(len(client.records), 3)
