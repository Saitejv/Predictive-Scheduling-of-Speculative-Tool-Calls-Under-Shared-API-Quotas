import unittest

from quota_spec.models import AgentState, Call, Observation, Snapshot
from quota_spec.refill_reserve import RefillDemand, RefillReserve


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
