import unittest
from unittest.mock import Mock, patch

from src.reliability.retry import (
    RetryExhaustedError,
    RetryPolicy,
    retry_call,
)


class TestRetryPolicy(unittest.TestCase):

    def test_delay_increases_exponentially_and_is_capped(self):
        policy = RetryPolicy(
            max_attempts=4,
            base_delay=2.0,
            max_delay=5.0,
            multiplier=3.0,
            jitter=0.0,
        )

        self.assertEqual(policy.delay_for_retry(1), 2.0)
        self.assertEqual(policy.delay_for_retry(2), 5.0)
        self.assertEqual(policy.delay_for_retry(3), 5.0)

    def test_jitter_adds_bounded_delay(self):
        policy = RetryPolicy(
            max_attempts=2,
            base_delay=2.0,
            max_delay=10.0,
            jitter=0.5,
        )

        with patch(
            "src.reliability.retry.random.uniform",
            return_value=0.5,
        ):
            delay = policy.delay_for_retry(1)

        self.assertEqual(delay, 2.5)

    def test_invalid_policy_is_rejected(self):
        invalid_values = [
            {"max_attempts": 0},
            {"base_delay": -1},
            {"max_delay": -1},
            {"base_delay": 5, "max_delay": 1},
            {"multiplier": 0.5},
            {"jitter": 1.5},
        ]

        for values in invalid_values:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    RetryPolicy(**values)

    def test_delay_rejects_invalid_retry_number(self):
        policy = RetryPolicy()

        with self.assertRaises(ValueError):
            policy.delay_for_retry(0)


class TestRetryCall(unittest.TestCase):

    def test_returns_on_first_success(self):
        operation = Mock(return_value=42)
        sleep_fn = Mock()

        result = retry_call(operation, sleep_fn=sleep_fn)

        self.assertEqual(result, 42)
        operation.assert_called_once()
        sleep_fn.assert_not_called()

    def test_retries_then_succeeds(self):
        operation = Mock(
            side_effect=[
                RuntimeError("first"),
                RuntimeError("second"),
                "ok",
            ]
        )
        sleep_fn = Mock()
        on_retry = Mock()
        policy = RetryPolicy(
            max_attempts=3,
            base_delay=1.0,
            max_delay=10.0,
            multiplier=2.0,
            jitter=0.0,
        )

        result = retry_call(
            operation,
            policy,
            retry_on=(RuntimeError,),
            sleep_fn=sleep_fn,
            on_retry=on_retry,
        )

        self.assertEqual(result, "ok")
        self.assertEqual(operation.call_count, 3)
        self.assertEqual(
            [call.args[0] for call in sleep_fn.call_args_list],
            [1.0, 2.0],
        )
        self.assertEqual(on_retry.call_count, 2)

    def test_exhausts_attempts(self):
        operation = Mock(side_effect=RuntimeError("boom"))
        sleep_fn = Mock()
        policy = RetryPolicy(
            max_attempts=2,
            base_delay=1.0,
            jitter=0.0,
        )

        with self.assertRaises(RetryExhaustedError) as caught:
            retry_call(
                operation,
                policy,
                retry_on=(RuntimeError,),
                sleep_fn=sleep_fn,
            )

        self.assertEqual(caught.exception.attempts, 2)
        self.assertIsInstance(
            caught.exception.last_error,
            RuntimeError,
        )
        self.assertIn("after 2 attempts", str(caught.exception))
        self.assertEqual(operation.call_count, 2)
        sleep_fn.assert_called_once_with(1.0)

    def test_non_retryable_exception_is_not_retried(self):
        operation = Mock(side_effect=ValueError("bad"))
        sleep_fn = Mock()

        with self.assertRaises(ValueError):
            retry_call(
                operation,
                retry_on=(RuntimeError,),
                sleep_fn=sleep_fn,
            )

        operation.assert_called_once()
        sleep_fn.assert_not_called()

    def test_retry_if_predicate_can_stop_retry(self):
        operation = Mock(side_effect=RuntimeError("fatal"))
        sleep_fn = Mock()

        with self.assertRaises(RuntimeError):
            retry_call(
                operation,
                retry_on=(RuntimeError,),
                retry_if=lambda exc: False,
                sleep_fn=sleep_fn,
            )

        operation.assert_called_once()
        sleep_fn.assert_not_called()

    def test_single_attempt_policy_does_not_sleep(self):
        operation = Mock(side_effect=RuntimeError("boom"))
        sleep_fn = Mock()

        with self.assertRaises(RetryExhaustedError):
            retry_call(
                operation,
                RetryPolicy(max_attempts=1),
                retry_on=(RuntimeError,),
                sleep_fn=sleep_fn,
            )

        sleep_fn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
