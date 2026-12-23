from __future__ import annotations

from typing import Any

from src.orchestrator.models import SonarVerificationResult
from src.utils.redaction import env_secret_values, redact_secrets


RESOLVED_STATUSES = frozenset({"RESOLVED", "CLOSED"})


class SonarQubeVerifier:
    """Trigger a scan and verify the original issue is resolved."""

    def __init__(
        self,
        client: Any,
        scanner: Any,
        *,
        timeout: int = 120,
        poll_interval: float = 2.0,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")

        if poll_interval <= 0:
            raise ValueError(
                "Poll interval must be greater than zero."
            )

        self.client = client
        self.scanner = scanner
        self.timeout = timeout
        self.poll_interval = poll_interval

    def verify(
        self,
        issue_key: str,
        *,
        baseline_quality_gate: str | None = None,
    ) -> SonarVerificationResult:
        key = issue_key.strip()

        if not key:
            return SonarVerificationResult(
                passed=False,
                issue_resolved=False,
                baseline_quality_gate=baseline_quality_gate,
                error="Issue key cannot be empty.",
            )

        scan = self.scanner.run()

        if not getattr(scan, "success", False):
            error = getattr(scan, "error", None) or (
                "SonarQube scan failed."
            )

            return SonarVerificationResult(
                passed=False,
                issue_resolved=False,
                scan_success=False,
                baseline_quality_gate=baseline_quality_gate,
                error=redact_secrets(
                    str(error),
                    env_secret_values(),
                ),
            )

        task_id = getattr(scan, "task_id", None)

        if not task_id:
            return SonarVerificationResult(
                passed=False,
                issue_resolved=False,
                scan_success=True,
                baseline_quality_gate=baseline_quality_gate,
                error=(
                    "SonarQube scanner did not produce a Compute "
                    "Engine task ID."
                ),
            )

        task_result = self.client.wait_for_ce_task(
            task_id,
            timeout=self.timeout,
            poll_interval=self.poll_interval,
        )

        if not task_result.success:
            return SonarVerificationResult(
                passed=False,
                issue_resolved=False,
                scan_success=True,
                baseline_quality_gate=baseline_quality_gate,
                error=redact_secrets(
                    str(
                        task_result.error
                        or "Could not verify SonarQube task."
                    ),
                    env_secret_values(),
                ),
            )

        task_data = task_result.data or {}
        task_status = str(
            task_data.get("status", "")
        ).upper()

        if task_status != "SUCCESS":
            return SonarVerificationResult(
                passed=False,
                issue_resolved=False,
                ce_task_status=task_status or None,
                scan_success=True,
                baseline_quality_gate=baseline_quality_gate,
                error=(
                    "SonarQube analysis task ended with status "
                    f"{task_status or 'UNKNOWN'}."
                ),
            )

        issue_result = self.client.get_issue(key)

        if not issue_result.success:
            return SonarVerificationResult(
                passed=False,
                issue_resolved=False,
                ce_task_status=task_status,
                scan_success=True,
                baseline_quality_gate=baseline_quality_gate,
                error=redact_secrets(
                    str(
                        issue_result.error
                        or "Could not retrieve issue status."
                    ),
                    env_secret_values(),
                ),
            )

        issue_data = issue_result.data or {}
        issue_found = bool(issue_data.get("found"))
        issue = issue_data.get("issue") if issue_found else None

        if not issue_found:
            issue_status = "NOT_FOUND"
        elif isinstance(issue, dict) and issue.get("status"):
            issue_status = str(issue["status"]).upper()
        else:
            issue_status = "UNKNOWN"

        # An issue that SonarQube cannot return at all is not proof of a
        # fix: an incomplete or misconfigured scan (wrong project, missing
        # sources, missing external-issues report) looks identical. Only an
        # issue that SonarQube still returns with a resolved or closed
        # status counts as resolved.
        issue_resolved = (
            issue_found and issue_status in RESOLVED_STATUSES
        )

        gate_result = self.client.get_quality_gate()

        if not gate_result.success:
            return SonarVerificationResult(
                passed=False,
                issue_resolved=issue_resolved,
                issue_found=issue_found,
                issue_status=issue_status,
                ce_task_status=task_status,
                scan_success=True,
                baseline_quality_gate=baseline_quality_gate,
                error=redact_secrets(
                    "Could not retrieve SonarQube quality gate: "
                    f"{gate_result.error or 'unknown error'}",
                    env_secret_values(),
                ),
            )

        gate_data = gate_result.data or {}
        quality_gate_status = (
            str(gate_data.get("status", "")).upper() or None
        )
        reasons: list[str] = []

        if not issue_found:
            reasons.append(
                f"Issue {key} was not returned by SonarQube after the "
                "rescan, so resolution cannot be confirmed. The scan "
                "may be incomplete."
            )
        elif not issue_resolved:
            reasons.append(
                f"Issue {key} is still {issue_status}."
            )

        if (
            baseline_quality_gate
            and baseline_quality_gate.upper() == "OK"
            and quality_gate_status != "OK"
        ):
            reasons.append(
                "Quality gate regressed from OK to "
                f"{quality_gate_status or 'UNKNOWN'}."
            )

        passed = not reasons

        return SonarVerificationResult(
            passed=passed,
            issue_resolved=issue_resolved,
            issue_found=issue_found,
            issue_status=issue_status,
            ce_task_status=task_status,
            quality_gate_status=quality_gate_status,
            baseline_quality_gate=baseline_quality_gate,
            scan_success=True,
            error=" ".join(reasons) if reasons else None,
        )
