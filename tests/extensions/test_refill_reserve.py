import unittest

from quota_spec.models import AgentState, Call, Observation, Snapshot, Step, Task
from quota_spec.refill_reserve import RefillDemand, RefillReserve
from quota_spec.replay import Replay


def step(tool, think, duration):
    return {"tool": tool, "actor_duration_s": think, "tool_duration_s": duration}


class RefillReserveTests(unittest.TestCase):
    def test_counts_condition_on_elapsed_phase_and_exclude_refill_boundary(self):
        demand = RefillDemand(
            [
                {"steps": [step("search", 1, 1)]},
                {"steps": [step("search", 3, 1), step("search", 0, 1)]},
            ]
        )
        thinking = AgentState("owner", 2, 0, "thinking", 0)
        running = AgentState("owner", 0, 0, "running", 0)
        self.assertEqual(demand.counts(thinking, 1), {0: 1.0})
        self.assertEqual(demand.counts(thinking, 2.1), {2: 1.0})
        self.assertEqual(demand.counts(running, 1.1), {0: 0.5, 1: 0.5})

    def test_peer_demand_changes_admission_at_same_quota_balance(self):
        demand = RefillDemand([{"steps": [step("search", 1, 1)]}])
        owner = AgentState("owner", 0, 0, "running", 0)
        peer = AgentState("peer", 0, 0, "thinking", 0)
        observation = Observation(
            0, "owner", 0, Call.search("query"), 1, 0, Snapshot(2, 3, (owner, peer))
        )
        full = RefillReserve(demand, 0.2)
        own = RefillReserve(demand, 0.2, own_only=True)
        self.assertFalse(full.admit(observation))
        self.assertTrue(own.admit(observation))
        self.assertEqual(full.last_decision["spill_probability"], 1)

    def test_indexed_adapter_uses_current_age_and_retains_terminal_thinking(self):
        call = Call.search("query")
        development = (
            Task("short", 0, (Step(1, call, 1),), final_think_s=1),
            Task("long", 0, (Step(3, call, 1),), final_think_s=4),
        )
        demand = RefillDemand.from_tasks(development)
        peer = AgentState("peer", 0, 0, "thinking", 0)
        self.assertEqual(demand.counts(peer, 2), {1: 0.5, 0: 0.5})
        self.assertEqual(demand.counts(peer, 2, now_s=2), {1: 1.0})
        answering = AgentState("peer", 4, 1, "thinking", 4)
        self.assertEqual(demand.counts(answering, 2, now_s=6), {0: 1.0})

    def test_indexed_exact_guess_reuses_one_call_without_overspending(self):
        call = Call.search("query")
        development = (Task("development", 0, (Step(0.5, call, 0.2),)),)
        evaluation = (Task("held-out", 0, (Step(0.5, call, 0.2, call, 0.2),)),)
        policy = RefillReserve(RefillDemand.from_tasks(development), 0, decision_charge_s=0.01)
        runner = Replay(evaluation, 2, 1, nonblocking_admission=True)

        result = runner.run(policy)

        self.assertEqual(result.metrics["reuse_hits"], 1)
        self.assertEqual(result.metrics["calls_started"], 1)
        self.assertEqual(result.metrics["unused_speculative_calls"], 0)
        self.assertAlmostEqual(result.metrics["mean_completion_s"], 0.5)
        self.assertAlmostEqual(result.metrics["modeled_decision_overhead_s"], 0.01)
