import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.orchestrator.models import (
    SonarVerificationResult,
    TestResult,
    TestSuiteResult,
)
from src.remediation.validation import (
    RemediationValidator,
    TestRunner,
)


class TestRunnerUnit(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_directory.name)
        self.runner = TestRunner(self.repo, timeout=5)

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_successful_command(self):
        result = self.runner.run_command(
            [sys.executable, "-c", "print('ok')"]
        )

        self.assertTrue(result.passed)
        self.assertEqual(result.exit_code, 0)
        self.assertIn("ok", result.output)
        self.assertIsNone(result.error)

    def test_failed_command(self):
        result = self.runner.run_command(
            [
                sys.executable,
                "-c",
                "import sys; print('bad'); sys.exit(3)",
            ]
        )

        self.assertFalse(result.passed)
        self.assertEqual(result.exit_code, 3)
        self.assertIn("bad", result.output)
        self.assertIn("exit", result.error)

    def test_timeout(self):
        runner = TestRunner(self.repo, timeout=0.1)
        result = runner.run_command(
            [
                sys.executable,
                "-c",
                "import time; time.sleep(2)",
            ]
        )

        self.assertFalse(result.passed)
        self.assertTrue(result.timed_out)
        self.assertIn("exceeded", result.error)

    def test_launch_error(self):
        result = self.runner.run_command(
            ["definitely-not-a-real-executable-nightcrew"]
        )

        self.assertFalse(result.passed)
        self.assertIn("Could not launch", result.error)

    def test_empty_command_is_rejected(self):
        self.assertFalse(self.runner.run_command([]).passed)
        self.assertFalse(self.runner.run_command([" "]).passed)

    @patch.dict(
        os.environ,
        {"TEST_API_KEY": "super-secret-value"},
    )
    def test_redacts_secret_from_output(self):
        result = self.runner.run_command(
            [
                sys.executable,
                "-c",
                (
                    "import os; "
                    "print(os.environ['TEST_API_KEY'])"
                ),
            ]
        )

        self.assertTrue(result.passed)
        self.assertNotIn("super-secret-value", result.output)
        self.assertIn("REDACTED", result.output)

    def test_run_commands_requires_commands(self):
        result = self.runner.run_commands([])

        self.assertFalse(result.passed)
        self.assertIn("No test", result.error)

    def test_run_commands_runs_all_commands(self):
        result = self.runner.run_commands(
            [
                [sys.executable, "-c", "print('one')"],
                [sys.executable, "-c", "print('two')"],
            ]
        )

        self.assertTrue(result.passed)
        self.assertEqual(len(result.results), 2)

    def test_constructor_validation(self):
        with self.assertRaises(NotADirectoryError):
            TestRunner(self.repo / "missing")

        with self.assertRaises(ValueError):
            TestRunner(self.repo, timeout=0)


class TestRemediationValidator(unittest.TestCase):

    def setUp(self):
        self.test_runner = Mock()
        self.sonar_verifier = Mock()
        self.validator = RemediationValidator(
            self.test_runner,
            self.sonar_verifier,
        )

    def test_skips_sonar_when_tests_fail(self):
        self.test_runner.run_commands.return_value = TestSuiteResult(
            results=[
                TestResult(
                    command=["pytest", "-q"],
                    exit_code=1,
                    passed=False,
                    output="failed",
                    error="Test command exited with code 1.",
                )
            ],
            passed=False,
            error="One or more test or validation commands failed.",
        )

        outcome = self.validator.validate("issue-1", [["pytest", "-q"]])

        self.assertFalse(outcome.passed)
        self.assertIsNone(outcome.sonar_verification)
        self.assertIn(
            "One or more test or validation commands failed.",
            outcome.reasons,
        )
        self.sonar_verifier.verify.assert_not_called()

    def test_runs_sonar_when_tests_pass(self):
        self.test_runner.run_commands.return_value = TestSuiteResult(
            results=[
                TestResult(
                    command=["pytest", "-q"],
                    exit_code=0,
                    passed=True,
                    output="1 passed",
                )
            ],
            passed=True,
        )
        self.sonar_verifier.verify.return_value = SonarVerificationResult(
            passed=True,
            issue_resolved=True,
            issue_status="RESOLVED",
        )

        outcome = self.validator.validate(
            "issue-1",
            [["pytest", "-q"]],
            baseline_quality_gate="OK",
        )

        self.assertTrue(outcome.passed)
        self.assertEqual(outcome.reasons, [])
        self.sonar_verifier.verify.assert_called_once_with(
            "issue-1",
            baseline_quality_gate="OK",
        )

    def test_rejects_when_sonar_verification_fails(self):
        self.test_runner.run_commands.return_value = TestSuiteResult(
            results=[],
            passed=True,
        )
        self.sonar_verifier.verify.return_value = SonarVerificationResult(
            passed=False,
            issue_resolved=False,
            issue_status="OPEN",
            error="Issue issue-1 is still OPEN.",
        )

        outcome = self.validator.validate("issue-1", [["pytest"]])

        self.assertFalse(outcome.passed)
        self.assertEqual(
            outcome.reasons,
            ["Issue issue-1 is still OPEN."],
        )


if __name__ == "__main__":
    unittest.main()
