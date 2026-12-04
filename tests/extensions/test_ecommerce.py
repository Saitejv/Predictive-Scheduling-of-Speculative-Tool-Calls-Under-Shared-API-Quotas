import unittest
from pathlib import Path

from quota_spec.ecommerce import (
    DEFAULT_RESULTS_PATH,
    evaluate_ecommerce,
    guess_hit_rate,
    restrict_prefetches,
    tau_bench_item_to_task,
)
from quota_spec.models import Call, Step, Task
from quota_spec.refill_reserve import RefillDemand


class EcommerceAdapterTests(unittest.TestCase):
    def test_tau_bench_item_to_task_canonicalizes_args_and_attaches_speculation(self):
        item = {
            "task_id": 42,
            "user_typing_time": [10.0, 20.0],
            "traj": [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "hi"},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {"function": {"name": "get_order_details", "arguments": '{"b": 2, "a": 1}'}}
                    ],
                },
                {"role": "tool", "content": "ok"},
                {"role": "user", "content": "next"},
                {
                    "role": "assistant",
                    "tool_calls": [
                        {"function": {"name": "get_product_details", "arguments": '{"id": "p1"}'}}
                    ],
                },
            ],
            "guesser_logs": [
                {
                    "turn_id": 3,
                    "deciders": [
                        {
                            "trajectory": [
                                {
                                    "output": {
                                        "tool_calls": [
                                            {
                                                "function": {
                                                    "name": "get_product_details",
                                                    "arguments": '{"id": "p1"}',
                                                }
                                            }
                                        ]
                                    }
                                }
                            ]
                        }
                    ],
                }
            ],
        }
        task = tau_bench_item_to_task(item)
        self.assertIsNotNone(task)
        self.assertEqual(task.task_id, "tau-42")
        self.assertEqual(len(task.steps), 2)
        self.assertEqual(task.steps[0].required.arguments_json, '{"a": 1, "b": 2}')
        self.assertIsNone(task.steps[0].candidate)
        self.assertEqual(task.steps[1].candidate, task.steps[1].required)

    def test_retail_replay_only_prefetches_lookups_and_forecasts_charged_tools(self):
        lookup = Call("get_order_details", '{"order_id":"one"}')
        update = Call("cancel_pending_order", '{"order_id":"one"}')
        task = Task(
            task_id="retail",
            arrival_s=0.0,
            steps=(
                Step(think_s=0.2, required=lookup, duration_s=0.25, candidate=update),
                Step(think_s=0.2, required=update, duration_s=0.25, candidate=lookup),
            ),
        )
        (filtered,) = restrict_prefetches((task,))
        self.assertIsNone(filtered.steps[0].candidate)
        self.assertEqual(filtered.steps[1].required, update)
        self.assertEqual(filtered.steps[1].candidate, lookup)
        self.assertEqual(guess_hit_rate((filtered,))["exact_matches"], 0)

        demand = RefillDemand.from_tasks((filtered,), all_quota_tools=True)
        ((duration, offsets),) = demand.rows[0, "thinking"]
        self.assertEqual(duration, 0.2)
        self.assertEqual(len(offsets), 2)

    @unittest.skipUnless(DEFAULT_RESULTS_PATH.exists(), "upstream tau-bench results not present")
    def test_evaluate_ecommerce_runs_all_policies(self):
        report = evaluate_ecommerce(Path(DEFAULT_RESULTS_PATH))
        self.assertGreater(report["evaluation_stats"]["exact_matches"], 0)
        for profile in report["profiles"].values():
            self.assertIn("no_speculation", profile["policies"])
            self.assertIn("arrival_refill_reserve", profile["policies"])
            self.assertIn("quota_guard", profile["policies"])
