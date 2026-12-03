import unittest
from dataclasses import replace

from quota_spec.gateway import Gateway
from quota_spec.models import AgentState, Call, Observation, Snapshot, Step, Task
from quota_spec.policies import NoSpeculation
from quota_spec.refill_reserve import ArrivalReserve, RefillDemand, RefillReserve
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

    def test_open_reserve_applies_only_after_recent_starts_with_free_workers(self):
        owner = AgentState("owner", 0, 0, "thinking", 0)
        peer = AgentState("peer", 0, 0, "thinking", 0)
        snapshot = Snapshot(2, 1, (owner,), last_task_started_s=0)
        state = Observation(0, "owner", 0, Call.search("guess"), 1, 0, snapshot)
        reserve = ArrivalReserve(2, 0.5)

        self.assertEqual(reserve.slots(state), 1)
        self.assertEqual(reserve.slots(replace(state, now_s=0.5)), 0)
        self.assertEqual(
            reserve.slots(replace(state, snapshot=replace(snapshot, agents=(owner, peer)))), 0
        )
        self.assertEqual(
            reserve.slots(replace(state, snapshot=replace(snapshot, pending_submissions=0))), 0
        )
        self.assertEqual(
            reserve.slots(
                replace(state, now_s=0.75, snapshot=replace(snapshot, pending_submissions=1))
            ),
            1,
        )

    def test_staggered_arrival_keeps_early_optional_call_from_delaying_a_peer(self):
        call = Call.search("required")
        demand = RefillDemand.from_tasks((Task("dev", 0, (Step(1.2, call, 0.05),)),))
        owner = Task("owner", 0, (Step(1.2, call, 0.05, Call.search("guess"), 0.05),))
        peer = Task("peer", 0.25, (Step(0.1, call, 0.05),), deadline_s=0.5)

        for submitted_together in (False, True):
            with self.subTest(submitted_together=submitted_together):
                replay = Replay(
                    (owner, peer),
                    1,
                    1,
                    nonblocking_admission=True,
                    submitted_together=submitted_together,
                )
                original = replay.run(RefillReserve(demand, 0, decision_charge_s=0))
                guarded = replay.run(
                    RefillReserve(demand, 0, decision_charge_s=0, arrivals=ArrivalReserve(2))
                )
                baseline = replay.run(NoSpeculation())
                self.assertAlmostEqual(original.metrics["per_agent_wait_s"]["peer"], 0.65)
                self.assertEqual(original.metrics["deadline_misses"], 1)
                self.assertEqual(guarded.metrics["per_agent_wait_s"]["peer"], 0.0)
                self.assertEqual(
                    guarded.metrics["task_finish_s"], baseline.metrics["task_finish_s"]
                )
                self.assertEqual(guarded.metrics["deadline_misses"], 0)
                decision = next(
                    event for event in guarded.events if event["event"] == "candidate_decided"
                )
                self.assertEqual(decision["arrival_reserve_slots"], 1)

    def test_no_spare_capacity_yields_to_reserve_even_with_large_spill_limit(self):
        task = Task("dev", 0, (Step(2, Call.search("required"), 0.05),))
        policy = RefillReserve(RefillDemand.from_tasks((task,)), 1, arrivals=ArrivalReserve(2))
        agent = AgentState("owner", 0, 0, "thinking", 0)
        snapshot = Snapshot(1, 1, (agent,), pending_submissions=1)
        state = Observation(0, "owner", 0, Call.search("guess"), 1, 0, snapshot)
        self.assertFalse(policy.admit(state))
        self.assertEqual(policy.last_decision["arrival_reserve_slots"], 1)

    def test_full_worker_cohort_can_still_reuse_a_profitable_search(self):
        call = Call.search("required")
        development = (Task("dev", 0, (Step(0.5, call, 0.2),)),)
        evaluation = (
            Task("owner", 0, (Step(0.5, call, 0.2, call, 0.2),)),
            Task("peer", 0, (Step(0.5, call, 0.2),)),
        )
        replay = Replay(evaluation, 3, 1, nonblocking_admission=True)
        policy = RefillReserve(
            RefillDemand.from_tasks(development),
            0,
            decision_charge_s=0.01,
            arrivals=ArrivalReserve(2),
        )
        result = replay.run(policy)
        self.assertEqual(result.metrics["reuse_hits"], 1)
        self.assertEqual(result.metrics["unused_speculative_calls"], 0)
        self.assertEqual(result.metrics["calls_started"], 2)
        self.assertAlmostEqual(result.metrics["per_agent_completion_s"]["owner"], 0.5)


class ArrivalGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_submissions_remain_count_only_until_agents_start(self):
        observations = []

        class Capture:
            def admit(self, state):
                observations.append(state.snapshot)
                return False

        async def tool(_):
            return []

        gateway = Gateway(
            tool, policy=Capture(), submitted_task_ids=("first", "second", "cancelled")
        )
        clock = [0.0]
        gateway.now = lambda: clock[0]
        self.addAsyncCleanup(gateway.close)
        candidate = Call.search("guess")
        await gateway.observe(AgentState("first", 0, 0, "thinking", 0))
        await gateway.speculate("first", candidate)
        await gateway.finish_task("cancelled")
        clock[0] = 0.25
        await gateway.observe(AgentState("first", 0.25, 1, "thinking", 0.25))
        await gateway.speculate("first", candidate)
        clock[0] = 0.5
        await gateway.observe(AgentState("second", 0.5, 0, "thinking", 0.5))
        await gateway.speculate("second", candidate)

        self.assertEqual([s.pending_submissions for s in observations], [2, 1, 0])
        self.assertEqual([s.last_task_started_s for s in observations], [0.0, 0.0, 0.5])
        self.assertEqual([a.task_id for a in observations[0].agents], ["first"])
