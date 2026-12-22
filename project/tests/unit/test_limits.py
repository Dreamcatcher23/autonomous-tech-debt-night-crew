import unittest

from src.reliability.limits import (
    ExecutionDeadline,
    ExecutionTimeLimitExceeded,
)


class TestExecutionDeadline(unittest.TestCase):

    def test_tracks_elapsed_and_remaining_time(self):
        now = 0.0
        deadline = ExecutionDeadline(10.0, clock=lambda: now)
        now = 4.0

        self.assertFalse(deadline.expired())
        self.assertEqual(deadline.elapsed(), 4.0)
        self.assertEqual(deadline.remaining(), 6.0)
        deadline.check("test operation")

    def test_expired_deadline_raises(self):
        now = 0.0
        deadline = ExecutionDeadline(10.0, clock=lambda: now)
        now = 11.0

        self.assertTrue(deadline.expired())
        self.assertEqual(deadline.remaining(), 0.0)

        with self.assertRaises(ExecutionTimeLimitExceeded) as caught:
            deadline.check("test operation")

        self.assertIn("test operation", str(caught.exception))
        self.assertIn("10.0 second", str(caught.exception))

    def test_context_manager_checks_on_entry_and_exit(self):
        now = 0.0
        deadline = ExecutionDeadline(10.0, clock=lambda: now)
        now = 11.0

        with self.assertRaises(ExecutionTimeLimitExceeded):
            with deadline:
                pass

    def test_context_manager_checks_on_exit(self):
        now = 0.0
        deadline = ExecutionDeadline(10.0, clock=lambda: now)

        with self.assertRaises(ExecutionTimeLimitExceeded):
            with deadline:
                now = 11.0

    def test_context_manager_preserves_original_exception(self):
        now = 0.0
        deadline = ExecutionDeadline(10.0, clock=lambda: now)

        with self.assertRaises(ValueError):
            with deadline:
                now = 11.0
                raise ValueError("original failure")

    def test_invalid_duration_is_rejected(self):
        with self.assertRaises(ValueError):
            ExecutionDeadline(0)


if __name__ == "__main__":
    unittest.main()
