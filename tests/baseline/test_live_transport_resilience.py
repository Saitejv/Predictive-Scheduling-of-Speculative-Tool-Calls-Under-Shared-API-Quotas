import asyncio
import json
import socket
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from quota_spec.capture import ACTIVE_CAPTURE, Capture
from quota_spec.hotpot_runtime import Events, MockChat, MockSearch, Runtime
from quota_spec.live_context_audit import audit
from quota_spec.multi_agent import parser, run
from quota_spec.transport import LiveChat, OptionalExpired


class ResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_planner_splits_system_and_gates_reasoning_parameter(self):
        from quota_spec.quota_speculation import DIRECT_MARKER, DIRECT_SEPARATOR, response_format

        payloads = []

        async def handler(request):
            payloads.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"queries":[]}'}}],
                    "usage": {"cost": 0.00001},
                },
            )

        prompt = f"{DIRECT_MARKER}\nSystem instructions{DIRECT_SEPARATOR}User turn propose up to 2 distinct"
        with tempfile.TemporaryDirectory() as temp:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                prices = {
                    "google/gemini-2.5-flash": {"prompt": "0", "completion": "0"},
                    "openai/gpt-4.1-nano": {"prompt": "0", "completion": "0"},
                }
                supported = {
                    "google/gemini-2.5-flash": ["reasoning", "response_format"],
                    "openai/gpt-4.1-nano": ["response_format"],
                }
                for model in ("google/gemini-2.5-flash", "openai/gpt-4.1-nano"):
                    chat = LiveChat(
                        client,
                        "fixture-key",
                        prices,
                        Path(temp),
                        Events(),
                        0.01,
                        5,
                        model,
                        model,
                        supported_parameters=supported,
                    )
                    await chat.call(prompt, "speculative_actor", "episode", 1)
        self.assertEqual(payloads[0]["messages"][0]["role"], "system")
        self.assertEqual(payloads[0]["messages"][1]["role"], "user")
        self.assertEqual(payloads[0]["max_tokens"], 64)
        self.assertEqual(payloads[0]["temperature"], 0.0)
        self.assertEqual(payloads[0]["response_format"], response_format(2))
        self.assertEqual(payloads[0]["reasoning"], {"effort": "none"})
        self.assertNotIn("reasoning", payloads[1])

    async def test_schema_is_sent_only_for_direct_speculative_planner(self):
        from quota_spec.quota_speculation import MARKER, response_format

        payloads = []

        async def handler(request):
            payloads.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"queries":[]}'}}],
                    "usage": {"cost": 0.00001},
                },
            )

        with tempfile.TemporaryDirectory() as temp:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                chat = LiveChat(
                    client,
                    "fixture-key",
                    {"fixture": {"prompt": "0", "completion": "0"}},
                    Path(temp),
                    Events(),
                    0.01,
                    5,
                    "fixture",
                    "fixture",
                    actor_seed=585,
                )
                for role in ["actor", "observation_speculator", "speculative_actor"]:
                    await chat.call(MARKER, role, "episode", 1)
                await chat.call(MARKER, "actor", "episode:speculative", 1)
                from quota_spec.team_context import gate_context, gate_prompt
                from tests.baseline.test_team_context import observed

                await chat.call(
                    gate_prompt(gate_context(observed(), "team")), "speculative_actor", "episode", 1
                )
        self.assertNotIn("response_format", payloads[0])
        self.assertNotIn("response_format", payloads[1])
        self.assertEqual(payloads[2]["response_format"], response_format())
        self.assertEqual(payloads[2]["provider"], {"require_parameters": True})
        self.assertNotIn("frequency_penalty", payloads[2])
        self.assertNotIn("presence_penalty", payloads[2])
        self.assertIn("frequency_penalty", payloads[0])
        self.assertEqual(payloads[0]["seed"], payloads[3]["seed"])
        self.assertNotIn("seed", payloads[1])
        self.assertNotIn("seed", payloads[2])
        self.assertEqual(
            payloads[4]["response_format"]["json_schema"]["schema"]["properties"]["queries"][
                "items"
            ]["enum"],
            ["candidate"],
        )
        self.assertNotIn("seed", payloads[4])

    async def test_provider_502_retries_with_separate_nodes_and_conservative_budget(self):
        attempts = []

        async def handler(request):
            attempts.append(request)
            if len(attempts) == 1:
                return httpx.Response(502, json={"error": {"message": "Provider error"}})
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "Finish[fixture]"}}],
                    "usage": {"cost": 0.0001},
                },
            )

        with tempfile.TemporaryDirectory() as temp:
            root, events = Path(temp), Events()
            capture = Capture(root / "capture", events.start)
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                chat = LiveChat(
                    client,
                    "fixture-key",
                    {"fixture": {"prompt": "0", "completion": ".000001"}},
                    root,
                    events,
                    0.01,
                    3,
                    "fixture",
                    "fixture",
                    reserve_unknown_cost=True,
                )
                module = types.SimpleNamespace(HotPotQARun=type("Parser", (), {}))
                runtime = Runtime(module, chat, None, events, "", capture=capture, model_retries=1)
                result, _ = await runtime.model("observed prompt", "actor", "episode", 1)
                self.assertEqual(result, "Finish[fixture]")
                self.assertEqual(len(attempts), 2)
                self.assertEqual([n["status"] for n in capture.nodes], ["failed", "completed"])
                self.assertIsNone(chat.records[0]["cost_usd"])
                self.assertEqual(
                    chat.records[0]["budget_charge_source"], "unknown_cost_upper_bound"
                )
                self.assertAlmostEqual(chat.spent, 0.0011)
                self.assertEqual(chat.reserved, 0)
                self.assertFalse(chat.unknown)
                self.assertEqual(capture.nodes[0]["usage"]["budget_charge_usd"], 0.001)
                self.assertNotIn("fixture-key", (root / "requests.jsonl").read_text())

    async def test_full_live_path_recovers_non_json_502_and_passes_independent_audit(self):
        original_client = httpx.AsyncClient
        failed = False

        async def handler(request):
            nonlocal failed
            if request.method == "GET":
                await asyncio.sleep(0.08)  # Setup must not advance the batch's quota clock.
                if request.url.path.endswith("/models"):
                    return httpx.Response(
                        200,
                        json={
                            "data": [
                                {
                                    "id": "fixture",
                                    "pricing": {"prompt": "0", "completion": ".000001"},
                                }
                            ]
                        },
                    )
                return httpx.Response(200, json={"data": {"usage": 0, "limit": 5}})
            node = ACTIVE_CAPTURE.get()[1]
            if node["branch"] == "actor" and not failed:
                failed = True
                return httpx.Response(502, text="Transient gateway HTML")
            payload = json.loads(request.content)
            content = await MockChat().call(
                payload["messages"][-1]["content"], node["branch"], node["episode"], node["step"]
            )
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": content}}],
                    "usage": {"cost": 0.00001, "prompt_tokens": 0, "completion_tokens": 0},
                },
            )

        def client(*args, **kwargs):
            return original_client(*args, **kwargs, transport=httpx.MockTransport(handler))

        with tempfile.TemporaryDirectory() as temp:
            args = parser().parse_args(
                [
                    "--backend",
                    "http",
                    "--policy",
                    "current_capacity",
                    "--actor",
                    "fixture",
                    "--speculator",
                    "fixture",
                    "--agents",
                    "2",
                    "--count",
                    "2",
                    "--capacity",
                    "100",
                    "--output",
                    str(Path(temp) / "live"),
                ]
            )
            with (
                patch("httpx.AsyncClient", side_effect=client),
                patch(
                    "quota_spec.multi_agent.WikiSearch",
                    side_effect=lambda module, events, **kwargs: MockSearch(events),
                ),
                patch.dict("os.environ", {"OPENROUTER_API_KEY": "test-only-key"}),
                patch.object(socket.socket, "connect", side_effect=AssertionError("Network")),
            ):
                result = await run(args)
                checked = audit(args.output)
            self.assertTrue(checked["passed"])
            self.assertEqual(result["failures"], 0)
            self.assertLess(result["batch_started_at_s"], 0.05)
            self.assertEqual(result["inference"]["failures"], 1)
            self.assertEqual(result["inference"]["unknown_cost_usd_requests"], 1)
            self.assertGreater(result["unknown_cost_upper_bound_usd"], 0)
            self.assertEqual(checked["episodes"], 2)

    async def test_expired_unsent_draft_is_skipped_without_http_or_budget_charge(self):
        called = []

        async def handler(request):
            called.append(request)
            raise AssertionError("Expired optional work must not reach provider")

        with tempfile.TemporaryDirectory() as temp:
            root, events = Path(temp), Events()
            capture = Capture(root / "capture", events.start)
            active = True
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                chat = LiveChat(
                    client,
                    "fixture",
                    {"fixture": {"prompt": "0", "completion": "0"}},
                    root,
                    events,
                    0.1,
                    10,
                    "fixture",
                    "fixture",
                    optional_allowed=lambda episode: active,
                )
                chat.optional_semaphore = asyncio.Semaphore(0)
                task = asyncio.create_task(
                    capture.model(chat, "draft prompt", "speculative_actor", "a", 1)
                )
                await asyncio.sleep(0.005)
                active = False
                chat.optional_semaphore.release()
                with self.assertRaises(OptionalExpired):
                    await task
                self.assertFalse(called)
                self.assertEqual(chat.requests, 0)
                self.assertEqual(chat.spent, 0)
                self.assertEqual(capture.nodes[0]["status"], "skipped")
                self.assertNotIn("request_id", capture.nodes[0])


if __name__ == "__main__":
    unittest.main()
