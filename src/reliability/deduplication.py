from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AttemptEligibility:
    allowed: bool
    reason: str | None
    attempts_used: int


def issue_fingerprint(
    project_key: str,
    issue_key: str,
    *,
    rule: str = "",
    file_path: str = "",
) -> str:
    """Build a stable fingerprint for duplicate/attempt tracking."""

    project = project_key.strip()
    key = issue_key.strip()

    if not project:
        raise ValueError("project_key cannot be empty.")

    if not key:
        raise ValueError("issue_key cannot be empty.")

    payload = "\x1f".join(
        (
            project,
            key,
            rule.strip(),
            file_path.replace("\\", "/").strip(),
        )
    )

    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class RemediationGuard:
    """Prevent duplicate remediation and bound attempts per issue."""

    def __init__(
        self,
        store: Any,
        max_attempts_per_issue: int,
    ) -> None:
        if max_attempts_per_issue < 1:
            raise ValueError(
                "max_attempts_per_issue must be at least 1."
            )

        self.store = store
        self.max_attempts_per_issue = max_attempts_per_issue

    def check(self, fingerprint: str) -> AttemptEligibility:
        attempts = self.store.get_issue_attempts(fingerprint)
        remediation_attempts = [
            attempt
            for attempt in attempts
            if str(attempt.get("outcome", "")).lower() != "dry_run"
        ]

        if any(
            str(attempt.get("outcome", "")).lower() == "accepted"
            for attempt in remediation_attempts
        ):
            return AttemptEligibility(
                allowed=False,
                reason="Issue was already remediated successfully.",
                attempts_used=len(remediation_attempts),
            )

        if len(remediation_attempts) >= self.max_attempts_per_issue:
            return AttemptEligibility(
                allowed=False,
                reason=(
                    "Maximum remediation attempts reached "
                    f"({self.max_attempts_per_issue})."
                ),
                attempts_used=len(remediation_attempts),
            )

        return AttemptEligibility(
            allowed=True,
            reason=None,
            attempts_used=len(remediation_attempts),
        )

    def record_attempt(
        self,
        *,
        run_id: str,
        issue_key: str,
        fingerprint: str,
        attempt_number: int,
        outcome: str,
        started_at: str,
        finished_at: str,
        error: str | None = None,
    ) -> int:
        return self.store.record_issue_attempt(
            run_id=run_id,
            issue_key=issue_key,
            fingerprint=fingerprint,
            attempt_number=attempt_number,
            outcome=outcome,
            started_at=started_at,
            finished_at=finished_at,
            error=error,
        )
