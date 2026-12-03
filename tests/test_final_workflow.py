import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from quota_spec.admission import Demand, rollout
from quota_spec.collect_qa import collect
from quota_spec.fidelity import compare
from quota_spec.models import AgentState, Call, Observation, Snapshot, Step, Task
from quota_spec.qa import MockQA
from quota_spec.replay import Replay
from quota_spec.search import SearchCorpus


class DelayedAdmission:
    overhead_s = 0.25
    last_decision = {"fixture": True}

    def __init__(self, owner_admits):
        self.owner_admits = owner_admits

    def admit(self, state):
        self.overhead_s = 0.25 if state.task_id == "a" else 0
        return self.owner_admits if state.task_id == "a" else True


def starts(result):
    return [e for e in result.events if e["event"] == "call_started"]


class PriorityTests(unittest.TestCase):
    def test_required_readiness_wins_tie_with_delayed_decision(self):
        a = Task("a", 0, (Step(0.5, Call.search("a"), 0.01, Call.search("optional"), 0.01),))
        b = Task("b", 0, (Step(0.25, Call.search("b"), 0.01),))
        result = Replay((a, b), 1, 1).run(DelayedAdmission(True))
        self.assertEqual(result.metrics["task_finish_s"]["b"], 0.26)
        self.assertEqual(
            [(e["task_id"], e["window_index"]) for e in starts(result)], [("b", 0), ("a", 1)]
        )
        rejected = next(e for e in result.events if e["event"] == "candidate_decided")
        self.assertTrue(rejected["stale"])
        self.assertTrue(rejected["proposed"])

    def test_released_required_action_wins_tie_with_another_resumed_candidate(self):
        a = Task("a", 0, (Step(0.25, Call.search("a"), 0.01, Call.search("optional"), 0.01),))
        c = Call.search("c")
        b = Task("b", 0, (Step(0.5, c, 0.01, c, 0.01, candidate_delay_s=0.1),))
        result = Replay((a, b), 1, 1).run(DelayedAdmission(False))
        self.assertEqual(
            [(e["task_id"], e["time_s"]) for e in starts(result)], [("a", 0.25), ("b", 1)]
        )

    def test_owner_waits_for_its_own_matching_decision_at_the_boundary(self):
        call = Call.search("a")
        a = Task("a", 0, (Step(0.25, call, 0.01, call, 0.01),))
        result = Replay((a,), 1, 1).run(DelayedAdmission(True))
        self.assertEqual(len(starts(result)), 1)
        self.assertTrue(starts(result)[0]["speculative"])
        self.assertEqual(result.metrics["reuse_hits"], 1)
        self.assertEqual(result.metrics["task_finish_s"]["a"], 0.26)

    def test_refill_waiter_cannot_be_jumped_by_resumed_candidate(self):
        a = Task("a", 0, (Step(0.25, Call.search("a"), 0.01, Call.search("optional"), 0.01),))
        b = Task("b", 0, (Step(0.1, Call.search("b"), 0.01),))
        c = Task(
            "c",
            0,
            (Step(0.5, Call.search("c"), 0.01, Call.search("other"), 0.01, candidate_delay_s=0.2),),
        )
        waiting = Task("waiting", 0, (Step(0.15, Call.search("waiting"), 0.01),))
        result = Replay((a, b, c, waiting), 1, 0.25).run(DelayedAdmission(True))
        self.assertEqual(
            [(e["task_id"], e["window_index"]) for e in starts(result)],
            [
                ("b", 0),
                ("waiting", 1),
                ("a", 2),
                ("c", 3),
            ],
        )

    def test_rollout_spends_last_unit_on_unrelated_required_tie(self):
        a, b = (AgentState(i, 0, 0, "thinking", 0) for i in ("a", "b"))
        state = Observation(0, "a", 0, Call.search("a"), 1, 0, Snapshot(1, 1, (a, b)))
        demand = {
            "a": (Demand(0.5, 0.01, state.candidate),),
            "b": (Demand(0.25, 0.01, Call.search("b")),),
        }
        expected = {"a": 1.01, "b": 0.26}
        self.assertEqual(rollout(state, demand, False, 0.25, 3), expected)
        self.assertEqual(rollout(state, demand, True, 0.25, 3), expected)


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_development_only_collection_and_resume(self):
        data = Path("data")
        development = json.loads((data / "development.json").read_text())[:20]
        questions = set()

        class RecordingQA(MockQA):
            async def decide(self, question, history, final=False):
                questions.add(question)
                return await super().decide(question, history, final)

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "pilot"
            await collect(data, output, count=20, development_only=True, model_factory=RecordingQA)
            self.assertEqual(questions, {row["task_context"] for row in development})
            self.assertEqual(json.loads((output / "evaluation.json").read_text()), [])
            config = json.loads((output / "collection_config.json").read_text())
            self.assertEqual(config["selected_task_ids"], [row["task_id"] for row in development])
            with self.assertRaisesRegex(ValueError, "same source tasks"):
                await collect(data, output, count=20, resume=True, model_factory=RecordingQA)

    async def test_matched_gateway_and_replay_keep_reuse_and_refill(self):
        first, second = Call.search("Texas"), Call.search("Florida")
        task = Task("a", 0, (Step(0.04, first, 0.01, first, 0.01), Step(0.01, second, 0.01)))
        summary, rows, _, _ = await compare(
            (task,),
            SearchCorpus.load(Path("data/corpus.json")),
            capacity=1,
            window_s=0.2,
            service_s=0.01,
            policy_name="current_capacity",
        )
        self.assertTrue(summary["required_queries_and_results_equal"])
        self.assertTrue(summary["quota_valid"])
        self.assertEqual(summary["live_dispatches_by_window"], {0: 1, 1: 1})
        self.assertEqual(
            summary["live_dispatches_by_window"], summary["replay_dispatches_by_window"]
        )
        self.assertEqual(summary["live_joins"] + summary["live_reuse"], 1)
        self.assertTrue(rows[0]["results_equal"])


@unittest.skipUnless(importlib.util.find_spec("httpx"), "requires httpx")
class ProviderProbeTests(unittest.TestCase):
    def test_three_provider_probes_and_private_configuration(self):
        import httpx

        from quota_spec.configuration import predictor_for
        from quota_spec.preflight import probe_providers
        from quota_spec.qa import HTTPQA

        calls = []

        def handler(request):
            calls.append((request.url.host, request.headers.get("Authorization")))
            if request.url.host == "qa.test":
                return httpx.Response(
                    200,
                    json={
                        "model": "qa-served",
                        "choices": [
                            {"message": {"content": '{"action":"answer","answer":"fixture"}'}}
                        ],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "model": request.url.host,
                    "answers": {
                        key: {"type": "noul", "noul": 0.5} for key in ("reuse", "next", "continues")
                    },
                    "usage": {"input_tokens": 3, "output_tokens": 2},
                },
            )

        transport = httpx.MockTransport(handler)
        env = {
            "QA_CHAT_URL": "https://qa.test/v1/chat/completions",
            "QA_MODEL": "example",
            "QA_API_KEY": "qa-private",
            "QA_TIMEOUT_S": "8",
            "JEV_BASE_URL": "https://jev.test",
            "TYPESAFE_API_KEY": "jev-private",
            "JEV_INPUT_USD_PER_MILLION": "1",
            "JEV_OUTPUT_USD_PER_MILLION": "2",
            "KEV_BASE_URL": "http://kev.test",
            "KEV_REVISION": "fixture",
            "KEV_INPUT_USD_PER_MILLION": "0",
            "KEV_OUTPUT_USD_PER_MILLION": "0",
        }
        with (
            patch.dict("os.environ", env, clear=True),
            patch("quota_spec.qa.HTTPQA", side_effect=lambda: HTTPQA(transport=transport)),
            patch(
                "quota_spec.configuration.predictor_for",
                side_effect=lambda *a: predictor_for(*a, transport=transport),
            ),
        ):
            result = probe_providers(Path("data"), ("qa", "jev", "kev"))
        self.assertEqual(
            calls,
            [
                ("qa.test", "Bearer qa-private"),
                ("jev.test", "Bearer jev-private"),
                ("kev.test", None),
            ],
        )
        self.assertEqual({row["status"] for row in result.values()}, {"passed"})
        self.assertEqual(result["kev"]["cost_usd"], 0)
        self.assertAlmostEqual(result["jev"]["cost_usd"], 0.000007)
        self.assertNotIn("private", json.dumps(result))


@unittest.skipUnless(importlib.util.find_spec("httpx"), "requires httpx")
class QARecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_recovery_requests_one_terminal_answer_from_same_evidence(self):
        import httpx

        from quota_spec.qa import HTTPQA

        prompts = []

        def handler(request):
            messages = json.loads(request.content)["messages"]
            prompts.append(messages)
            reply = "unstructured action" if len(prompts) == 1 else "Ada Lovelace"
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

        with patch.dict(
            "os.environ", {"QA_RECOVER_ACTIONS": "1", "QA_FINAL_FORMAT": "plain"}, clear=True
        ):
            model = HTTPQA(
                url="http://qa.test/v1/chat/completions",
                model="test",
                transport=httpx.MockTransport(handler),
            )
            action = await model.decide("Who?", [])
        self.assertEqual(action, {"action": "answer", "answer": "Ada Lovelace"})
        self.assertEqual(prompts[0][1], prompts[1][1])
        self.assertIn("plain text", prompts[1][0]["content"])
        self.assertEqual([row["failure"] for row in model.records], ["JSONDecodeError", None])
        self.assertEqual([row["format_recovery"] for row in model.records], [False, True])
