import unittest
from unittest.mock import Mock

from src.integrations.sonarqube import SonarQubeResult
from src.orchestrator.models import SonarScanResult
from src.quality.sonar_verifier import SonarQubeVerifier


def make_scan(
    *,
    success: bool = True,
    task_id: str | None = "task-1",
    error: str | None = None,
) -> SonarScanResult:
    return SonarScanResult(
        success=success,
        exit_code=0 if success else 1,
        task_id=task_id,
        dashboard_url=None,
        stdout="",
        stderr="",
        error=error,
    )


class TestSonarQubeVerifier(unittest.TestCase):

    def setUp(self):
        self.client = Mock()
        self.scanner = Mock()
        self.verifier = SonarQubeVerifier(
            self.client,
            self.scanner,
            timeout=10,
            poll_interval=0.5,
        )
        self.scanner.run.return_value = make_scan()
        self.client.wait_for_ce_task.return_value = SonarQubeResult(
            success=True,
            data={"status": "SUCCESS"},
        )
        self.client.get_issue.return_value = SonarQubeResult(
            success=True,
            data={
                "found": True,
                "issue": {"status": "RESOLVED"},
            },
        )
        self.client.get_quality_gate.return_value = SonarQubeResult(
            success=True,
            data={"status": "OK"},
        )

    def test_successful_verification(self):
        result = self.verifier.verify(
            "issue-1",
            baseline_quality_gate="OK",
        )

        self.assertTrue(result.passed)
        self.assertTrue(result.issue_resolved)
        self.assertEqual(result.issue_status, "RESOLVED")
        self.assertEqual(result.ce_task_status, "SUCCESS")
        self.assertEqual(result.quality_gate_status, "OK")
        self.assertTrue(result.scan_success)
        self.assertIsNone(result.error)
        self.client.wait_for_ce_task.assert_called_once_with(
            "task-1",
            timeout=10,
            poll_interval=0.5,
        )

    def test_unresolved_issue_is_rejected(self):
        self.client.get_issue.return_value = SonarQubeResult(
            success=True,
            data={
                "found": True,
                "issue": {"status": "OPEN"},
            },
        )

        result = self.verifier.verify("issue-1")

        self.assertFalse(result.passed)
        self.assertFalse(result.issue_resolved)
        self.assertIn("still OPEN", result.error)

    def test_missing_issue_is_not_treated_as_resolved(self):
        """An issue absent after a rescan may mean an incomplete scan."""
        self.client.get_issue.return_value = SonarQubeResult(
            success=True,
            data={"found": False, "issue": None},
        )

        result = self.verifier.verify("issue-1")

        self.assertFalse(result.passed)
        self.assertFalse(result.issue_resolved)
        self.assertFalse(result.issue_found)
        self.assertEqual(result.issue_status, "NOT_FOUND")
        self.assertIn("cannot be confirmed", result.error)

    def test_closed_issue_is_resolved(self):
        self.client.get_issue.return_value = SonarQubeResult(
            success=True,
            data={"found": True, "issue": {"status": "CLOSED"}},
        )

        result = self.verifier.verify("issue-1")

        self.assertTrue(result.passed)
        self.assertTrue(result.issue_resolved)
        self.assertEqual(result.issue_status, "CLOSED")

    def test_scan_failure_is_rejected(self):
        self.scanner.run.return_value = make_scan(
            success=False,
            task_id=None,
            error="scanner failed",
        )

        result = self.verifier.verify("issue-1")

        self.assertFalse(result.passed)
        self.assertFalse(result.scan_success)
        self.assertIn("scanner failed", result.error)
        self.client.wait_for_ce_task.assert_not_called()

    def test_missing_task_id_is_rejected(self):
        self.scanner.run.return_value = make_scan(task_id=None)

        result = self.verifier.verify("issue-1")

        self.assertFalse(result.passed)
        self.assertIn("task ID", result.error)
        self.client.wait_for_ce_task.assert_not_called()

    def test_ce_wait_failure_is_rejected(self):
        self.client.wait_for_ce_task.return_value = SonarQubeResult(
            success=False,
            data=None,
            error="API unavailable",
        )

        result = self.verifier.verify("issue-1")

        self.assertFalse(result.passed)
        self.assertIn("API unavailable", result.error)

    def test_failed_ce_task_is_rejected(self):
        self.client.wait_for_ce_task.return_value = SonarQubeResult(
            success=True,
            data={"status": "FAILED"},
        )

        result = self.verifier.verify("issue-1")

        self.assertFalse(result.passed)
        self.assertEqual(result.ce_task_status, "FAILED")
        self.assertIn("FAILED", result.error)

    def test_issue_lookup_failure_is_rejected(self):
        self.client.get_issue.return_value = SonarQubeResult(
            success=False,
            data=None,
            error="issue API failed",
        )

        result = self.verifier.verify("issue-1")

        self.assertFalse(result.passed)
        self.assertIn("issue API failed", result.error)

    def test_quality_gate_fetch_failure_is_rejected(self):
        self.client.get_quality_gate.return_value = SonarQubeResult(
            success=False,
            data=None,
            error="gate API failed",
        )

        result = self.verifier.verify("issue-1")

        self.assertFalse(result.passed)
        self.assertIn("quality gate", result.error)

    def test_quality_gate_regression_is_rejected(self):
        self.client.get_quality_gate.return_value = SonarQubeResult(
            success=True,
            data={"status": "ERROR"},
        )

        result = self.verifier.verify(
            "issue-1",
            baseline_quality_gate="OK",
        )

        self.assertFalse(result.passed)
        self.assertIn("regressed", result.error)

    def test_failing_baseline_gate_does_not_reject_resolved_issue(self):
        self.client.get_quality_gate.return_value = SonarQubeResult(
            success=True,
            data={"status": "ERROR"},
        )

        result = self.verifier.verify(
            "issue-1",
            baseline_quality_gate="ERROR",
        )

        self.assertTrue(result.passed)

    def test_empty_issue_key_is_rejected(self):
        result = self.verifier.verify("   ")

        self.assertFalse(result.passed)
        self.assertIn("cannot be empty", result.error)
        self.scanner.run.assert_not_called()

    def test_constructor_validation(self):
        with self.assertRaises(ValueError):
            SonarQubeVerifier(
                self.client,
                self.scanner,
                timeout=0,
            )

        with self.assertRaises(ValueError):
            SonarQubeVerifier(
                self.client,
                self.scanner,
                poll_interval=0,
            )


if __name__ == "__main__":
    unittest.main()
