from __future__ import annotations

import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from src.orchestrator.models import (
    TestResult,
    TestSuiteResult,
    ValidationOutcome,
)
from src.utils.redaction import env_secret_values, redact_secrets


MAX_TEST_OUTPUT_CHARS = 20_000


def _coerce_output(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")

    if isinstance(value, str):
        return value

    return ""


class TestRunner:
    """Run configured test and validation commands inside a repository."""

    __test__ = False  # Not a pytest test class.

    def __init__(
        self,
        target_repo: str | Path,
        timeout: int = 300,
    ) -> None:
        self.target_repo = Path(target_repo).resolve()

        if not self.target_repo.is_dir():
            raise NotADirectoryError(
                f"Target repository does not exist: {self.target_repo}"
            )

        if timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")

        self.timeout = timeout

    def run_commands(
        self,
        commands: Sequence[Sequence[str]],
    ) -> TestSuiteResult:
        command_list = [list(command) for command in commands]

        if not command_list:
            return TestSuiteResult(
                results=[],
                passed=False,
                error=(
                    "No test or validation commands were configured."
                ),
            )

        results = [
            self.run_command(command) for command in command_list
        ]
        passed = all(result.passed for result in results)

        return TestSuiteResult(
            results=results,
            passed=passed,
            error=(
                None
                if passed
                else "One or more test or validation commands failed."
            ),
        )

    def run_command(self, command: Sequence[str]) -> TestResult:
        command_list = [str(part) for part in command]

        if not command_list or any(
            not part.strip() for part in command_list
        ):
            return TestResult(
                command=command_list,
                exit_code=None,
                passed=False,
                output="",
                error="Test command cannot be empty.",
            )

        started_at = time.monotonic()
        secrets = env_secret_values()

        try:
            completed = subprocess.run(
                command_list,
                cwd=self.target_repo,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                check=False,
                shell=False,
            )
        except subprocess.TimeoutExpired as exc:
            output = _coerce_output(exc.stdout)
            stderr = _coerce_output(exc.stderr)

            if stderr:
                output = (
                    f"{output}\n{stderr}" if output else stderr
                )

            return TestResult(
                command=command_list,
                exit_code=None,
                passed=False,
                output=redact_secrets(output, secrets),
                error=(
                    f"Test command exceeded {self.timeout} seconds."
                ),
                timed_out=True,
                duration_seconds=time.monotonic() - started_at,
            )
        except OSError as exc:
            return TestResult(
                command=command_list,
                exit_code=None,
                passed=False,
                output="",
                error=redact_secrets(
                    f"Could not launch test command: {exc}",
                    secrets,
                ),
                duration_seconds=time.monotonic() - started_at,
            )

        combined = completed.stdout or ""

        if completed.stderr:
            combined = (
                f"{combined}\n{completed.stderr}"
                if combined
                else completed.stderr
            )

        combined = redact_secrets(combined, secrets)

        if len(combined) > MAX_TEST_OUTPUT_CHARS:
            combined = (
                combined[:MAX_TEST_OUTPUT_CHARS]
                + "\n... [output truncated]"
            )

        passed = completed.returncode == 0

        return TestResult(
            command=command_list,
            exit_code=completed.returncode,
            passed=passed,
            output=combined,
            error=(
                None
                if passed
                else (
                    "Test command exited with code "
                    f"{completed.returncode}."
                )
            ),
            timed_out=False,
            duration_seconds=time.monotonic() - started_at,
        )


class RemediationValidator:
    """Run tests first, then SonarQube verification when tests pass."""

    def __init__(
        self,
        test_runner: Any,
        sonar_verifier: Any,
    ) -> None:
        self.test_runner = test_runner
        self.sonar_verifier = sonar_verifier

    def validate(
        self,
        issue_key: str,
        commands: Sequence[Sequence[str]],
        *,
        baseline_quality_gate: str | None = None,
    ) -> ValidationOutcome:
        test_suite = self.test_runner.run_commands(commands)

        if not test_suite.passed:
            reasons = [
                test_suite.error
                or "Tests or validation commands failed."
            ]

            for result in test_suite.results:
                if not result.passed and result.error:
                    reasons.append(result.error)

            deduplicated: list[str] = []

            for reason in reasons:
                if reason not in deduplicated:
                    deduplicated.append(reason)

            return ValidationOutcome(
                passed=False,
                test_suite=test_suite,
                sonar_verification=None,
                reasons=deduplicated,
            )

        verification = self.sonar_verifier.verify(
            issue_key,
            baseline_quality_gate=baseline_quality_gate,
        )
        reasons = []

        if not verification.passed:
            reasons.append(
                verification.error
                or "SonarQube verification failed."
            )

        return ValidationOutcome(
            passed=verification.passed,
            test_suite=test_suite,
            sonar_verification=verification,
            reasons=reasons,
        )
