import json
import unittest

from quota_spec.quota_speculation import parse_queries, planner_prompt


class QuotaPlannerTests(unittest.TestCase):
    def test_frozen_prompt_audit_never_executes_snapshot_code(self):
        from quota_spec.live_context_audit import frozen_prompt_builder

        source = """MARKER = "fixture"
raise RuntimeError("must not execute top-level code")
def planner_prompt(prefix, step, width, quota):
    return __import__("os").getcwd()
"""
        _, build = frozen_prompt_builder(source)
        with self.assertRaisesRegex(ValueError, "Unsupported frozen planner expression"):
            build("Observed prefix", 2, 3, None)

    def test_skip_width_and_untrusted_output(self):
        self.assertEqual(parse_queries('{"queries":[]}', 3), [])
        self.assertEqual(parse_queries('{"queries":["a","b"]}', 1), ["Search[a]"])
        self.assertEqual(parse_queries('{"queries":["a","a"]}', 3), ["Search[a]"])
        self.assertEqual(parse_queries('{"queries":["Exact Entity"]}', 3), ["Search[Exact Entity]"])
        for value in [
            {"queries": ["bad] Finish[wrong"]},
            {"queries": [" "]},
            {"queries": [1]},
            {"queries": "query"},
            {"queries": [], "answer": "wrong"},
        ]:
            with self.assertRaises(ValueError):
                parse_queries(json.dumps(value), 1)

    def test_blind_ablation_changes_only_context(self):
        blind = planner_prompt("Observed trajectory", 2, 3)
        quota = planner_prompt("Observed trajectory", 2, 3, {"remaining_calls": 2})
        self.assertTrue(quota.startswith(blind))
        self.assertIn('"remaining_calls":2', quota)

    def test_joint_instructions_use_peer_demand_instead_of_an_unconditional_count_floor(self):
        prompt = planner_prompt(
            "Observed trajectory",
            2,
            3,
            {
                "remaining_calls": 2,
                "observed_peers": {"workers": [{"worker": "peer", "phase": "thinking"}]},
            },
        )
        self.assertIn("Reserve calls for that competing demand", prompt)
        self.assertIn("Without observed_peers use that fallback", prompt)
        self.assertIn("not only this owner's cache hit", prompt)
        from pathlib import Path

        import quota_spec.quota_speculation as module
        from quota_spec.live_context_audit import frozen_prompt_builder

        _, frozen = frozen_prompt_builder(Path(module.__file__).read_text())
        self.assertEqual(
            frozen("Observed trajectory", 2, 3, None),
            planner_prompt("Observed trajectory", 2, 3, None),
        )

    def test_direct_prompt_is_auditable_without_executing_module(self):
        from pathlib import Path

        import quota_spec.quota_speculation as module
        from quota_spec.live_context_audit import frozen_prompt_builder
        from quota_spec.quota_speculation import DIRECT_MARKER, DIRECT_SEPARATOR, direct_prompt

        _, frozen = frozen_prompt_builder(
            Path(module.__file__).read_text(),
            function_name="direct_prompt",
            marker_name="DIRECT_MARKER",
            param_names=("examples", "prefix", "step", "width", "in_flight", "seen"),
        )
        for in_flight in (None, "Search[SuperMansion]"):
            built = direct_prompt("Examples\n", "Question: Q?\n", 2, 2, in_flight, ["SuperMansion"])
            self.assertTrue(built.startswith(DIRECT_MARKER + "\n"))
            self.assertIn(DIRECT_SEPARATOR, built)
            self.assertEqual(
                frozen("Examples\n", "Question: Q?\n", 2, 2, in_flight, ["SuperMansion"]),
                built,
            )

    def test_direct_quota_prompt_is_auditable_across_contention_tiers(self):
        from pathlib import Path

        import quota_spec.quota_speculation as module
        from quota_spec.live_context_audit import frozen_prompt_builder
        from quota_spec.quota_speculation import (
            DIRECT_MARKER,
            DIRECT_SEPARATOR,
            direct_quota_prompt,
        )

        _, frozen = frozen_prompt_builder(
            Path(module.__file__).read_text(),
            function_name="direct_quota_prompt",
            marker_name="DIRECT_MARKER",
            param_names=("examples", "prefix", "step", "width", "in_flight", "seen", "quota"),
        )
        for contention in ("low", "moderate", "high"):
            quota = {
                "remaining": 3,
                "capacity": 12,
                "refill_s": 1.5,
                "other_workers": 3,
                "contention": contention,
            }
            built = direct_quota_prompt(
                "Examples\n",
                "Question: Q?\n",
                2,
                2,
                "Search[SuperMansion]",
                ["SuperMansion"],
                quota,
            )
            self.assertTrue(built.startswith(DIRECT_MARKER + "\n"))
            self.assertIn(DIRECT_SEPARATOR, built)
            self.assertIn(f"contention={contention}", built)
            self.assertEqual(
                frozen(
                    "Examples\n",
                    "Question: Q?\n",
                    2,
                    2,
                    "Search[SuperMansion]",
                    ["SuperMansion"],
                    quota,
                ),
                built,
            )
