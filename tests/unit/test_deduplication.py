import unittest
from unittest.mock import Mock

from src.reliability.deduplication import (
    RemediationGuard,
    issue_fingerprint,
)


class TestIssueFingerprint(unittest.TestCase):

    def test_fingerprint_is_stable_and_differentiates_inputs(self):
        first = issue_fingerprint(
            "project",
            "issue-1",
            rule="python:S1481",
            file_path="project/app.py",
        )
        second = issue_fingerprint(
            "project",
            "issue-1",
            rule="python:S1481",
            file_path="project/app.py",
        )
        different = issue_fingerprint(
            "project",
            "issue-2",
            rule="python:S1481",
            file_path="project/app.py",
        )

        self.assertEqual(first, second)
        self.assertNotEqual(first, different)
        self.assertEqual(len(first), 64)

    def test_missing_keys_are_rejected(self):
        with self.assertRaises(ValueError):
            issue_fingerprint("", "issue-1")

        with self.assertRaises(ValueError):
            issue_fingerprint("project", " ")


class TestRemediationGuard(unittest.TestCase):

    def setUp(self):
        self.store = Mock()
        self.store.get_issue_attempts.return_value = []
        self.guard = RemediationGuard(self.store, 2)

    def test_allows_first_attempt(self):
        eligibility = self.guard.check("fingerprint")

        self.assertTrue(eligibility.allowed)
        self.assertIsNone(eligibility.reason)
        self.assertEqual(eligibility.attempts_used, 0)

    def test_blocks_already_remediated_issue(self):
        self.store.get_issue_attempts.return_value = [
            {"outcome": "accepted"},
        ]

        eligibility = self.guard.check("fingerprint")

        self.assertFalse(eligibility.allowed)
        self.assertIn("already remediated", eligibility.reason)
        self.assertEqual(eligibility.attempts_used, 1)

    def test_blocks_issue_at_attempt_limit(self):
        self.store.get_issue_attempts.return_value = [
            {"outcome": "rejected"},
            {"outcome": "failed"},
        ]

        eligibility = self.guard.check("fingerprint")

        self.assertFalse(eligibility.allowed)
        self.assertIn("Maximum remediation attempts", eligibility.reason)
        self.assertEqual(eligibility.attempts_used, 2)

    def test_dry_run_attempts_do_not_count(self):
        self.store.get_issue_attempts.return_value = [
            {"outcome": "dry_run"},
            {"outcome": "dry_run"},
            {"outcome": "dry_run"},
        ]

        eligibility = self.guard.check("fingerprint")

        self.assertTrue(eligibility.allowed)
        self.assertEqual(eligibility.attempts_used, 0)

    def test_invalid_attempt_limit_is_rejected(self):
        with self.assertRaises(ValueError):
            RemediationGuard(self.store, 0)

    def test_record_attempt_delegates_to_store(self):
        self.store.record_issue_attempt.return_value = 7

        result = self.guard.record_attempt(
            run_id="run-1",
            issue_key="issue-1",
            fingerprint="fingerprint",
            attempt_number=1,
            outcome="rejected",
            started_at="start",
            finished_at="finish",
            error="failed",
        )

        self.assertEqual(result, 7)
        self.store.record_issue_attempt.assert_called_once_with(
            run_id="run-1",
            issue_key="issue-1",
            fingerprint="fingerprint",
            attempt_number=1,
            outcome="rejected",
            started_at="start",
            finished_at="finish",
            error="failed",
        )


if __name__ == "__main__":
    unittest.main()
