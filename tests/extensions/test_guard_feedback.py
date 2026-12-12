import unittest

from quota_spec.benchmark import run_batches
from quota_spec.models import Call, Step, Task
from quota_spec.policies import QuotaGuard, SlackGuard
from quota_spec.replay import Replay


class GuardFeedbackTests(unittest.TestCase):
    tasks = tuple(Task(str(i), 0, (Step(0, Call.search(str(i)), 0.1),)) for i in range(2))

    def test_metered_wait_signals_saturation(self):
        for guard in (QuotaGuard(), SlackGuard()):
            with self.subTest(guard=type(guard).__name__):
                result = Replay(self.tasks, 1, 1).run(guard)
                self.assertEqual(result.metrics["required_waits_s"], [0, 1])
                self.assertTrue(guard.saw_saturation)
                guard.reset_feedback()
                Replay(self.tasks, 1, 1).run(guard, legacy_guard_feedback=True)
                self.assertFalse(guard.saw_saturation)

    def test_independent_groups_do_not_inherit_feedback(self):
        guard = SlackGuard(init_pressure=1.2)
        guard.pressure = 2
        guard.record_speculative_dispatch(5)
        guard.observe_wait(1)
        run_batches(self.tasks, ("one", 1, 1, 1, "burst", None), 7, guard, 0.1)
        self.assertEqual(guard.pressure, 1.2)
        self.assertIsNone(guard.last_window)
        self.assertFalse(guard.saw_saturation)
        self.assertEqual(guard.spec_in_window, 0)
