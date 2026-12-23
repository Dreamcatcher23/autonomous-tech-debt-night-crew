from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any


class Outcome(str, Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    FAILED = "failed"
    DRY_RUN = "dry_run"
    SKIPPED = "skipped"


def to_jsonable(value: Any) -> Any:
    """Convert dataclasses, enums, paths, and tuples to JSON-safe values."""

    if isinstance(value, Enum):
        return value.value

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, datetime):
        return value.isoformat()

    if is_dataclass(value) and not isinstance(value, type):
        return {
            item.name: to_jsonable(getattr(value, item.name))
            for item in fields(value)
        }

    if isinstance(value, dict):
        return {
            str(key): to_jsonable(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(item) for item in value]

    return value


@dataclass(frozen=True)
class SonarIssue:
    key: str
    rule: str
    severity: str
    issue_type: str
    component: str
    project: str
    message: str
    relative_path: str
    line: int | None = None
    status: str = "OPEN"
    resolution: str | None = None
    effort: str | None = None
    tags: tuple[str, ...] = ()
    raw: dict[str, Any] = field(
        default_factory=dict,
        compare=False,
        repr=False,
    )

    @classmethod
    def from_sonar(cls, data: dict[str, Any]) -> "SonarIssue":
        if not isinstance(data, dict):
            raise ValueError("SonarQube issue must be a JSON object.")

        key = str(data.get("key", "")).strip()

        if not key:
            raise ValueError("SonarQube issue is missing a key.")

        component = str(data.get("component", "")).strip()
        project = str(data.get("project", "")).strip()

        if ":" in component:
            _, relative_path = component.split(":", 1)
        elif component and component != project:
            relative_path = component
        else:
            relative_path = ""

        relative_path = relative_path.strip().lstrip("/")

        line_raw = data.get("line")

        if line_raw is None or line_raw == "":
            line = None
        else:
            try:
                line = int(line_raw)
            except (TypeError, ValueError):
                line = None

        tags_raw = data.get("tags") or []

        if isinstance(tags_raw, list):
            tags = tuple(str(tag) for tag in tags_raw)
        else:
            tags = ()

        resolution_raw = data.get("resolution")
        effort_raw = data.get("effort")

        return cls(
            key=key,
            rule=str(data.get("rule", "")),
            severity=str(data.get("severity", "MAJOR")).upper(),
            issue_type=str(data.get("type", "")),
            component=component,
            project=project,
            message=str(data.get("message", "")),
            relative_path=relative_path,
            line=line,
            status=str(data.get("status", "OPEN")).upper(),
            resolution=(
                str(resolution_raw)
                if resolution_raw is not None
                else None
            ),
            effort=str(effort_raw) if effort_raw is not None else None,
            tags=tags,
            raw=dict(data),
        )

    @property
    def is_resolved(self) -> bool:
        return self.status.upper() in {"RESOLVED", "CLOSED"}

    @property
    def is_unresolved(self) -> bool:
        return not self.is_resolved


@dataclass(frozen=True)
class PrioritizedIssue:
    issue: SonarIssue
    score: float
    severity_weight: int
    effort_minutes: int
    complexity_penalty: float
    estimated_effort: bool = False


@dataclass(frozen=True)
class SourceContext:
    file_path: str
    start_line: int
    end_line: int
    content: str
    total_lines: int
    sha256: str

    def numbered_content(self) -> str:
        lines = self.content.splitlines()

        return "\n".join(
            f"{self.start_line + index}: {line}"
            for index, line in enumerate(lines)
        )


@dataclass
class RemediationRecommendation:
    issue_key: str
    summary: str
    root_cause: str
    proposed_changes: list[str]
    affected_files: list[str]
    risk_level: str
    tests_to_run: list[str]
    rationale: str
    confidence: float | None = None

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
    ) -> "RemediationRecommendation":
        if not isinstance(data, dict):
            raise ValueError("Recommendation must be a JSON object.")

        def required_text(name: str) -> str:
            value = data.get(name)

            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"Recommendation field '{name}' must be a non-empty string."
                )

            return value.strip()

        def text_list(
            name: str,
            *,
            required: bool,
        ) -> list[str]:
            value = data.get(name)

            if value is None:
                if required:
                    raise ValueError(
                        f"Recommendation field '{name}' is required."
                    )
                return []

            if not isinstance(value, list):
                raise ValueError(
                    f"Recommendation field '{name}' must be a list."
                )

            items: list[str] = []
            seen: set[str] = set()

            for item in value:
                if not isinstance(item, str) or not item.strip():
                    raise ValueError(
                        f"Recommendation field '{name}' must contain non-empty strings."
                    )

                cleaned = item.strip()

                if cleaned not in seen:
                    seen.add(cleaned)
                    items.append(cleaned)

            if required and not items:
                raise ValueError(
                    f"Recommendation field '{name}' cannot be empty."
                )

            return items

        issue_key = required_text("issue_key")
        summary = required_text("summary")
        root_cause = required_text("root_cause")
        proposed_changes = text_list(
            "proposed_changes",
            required=True,
        )
        affected_files = text_list(
            "affected_files",
            required=False,
        )
        risk_level = required_text("risk_level").lower()

        if risk_level not in {"low", "medium", "high"}:
            raise ValueError(
                "Recommendation risk_level must be low, medium, or high."
            )

        tests_to_run = text_list("tests_to_run", required=False)
        rationale = required_text("rationale")

        confidence_raw = data.get("confidence")
        confidence: float | None = None

        if confidence_raw is not None:
            try:
                confidence = float(confidence_raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "Recommendation confidence must be a number."
                ) from exc

            if not 0.0 <= confidence <= 1.0:
                raise ValueError(
                    "Recommendation confidence must be between 0 and 1."
                )

        return cls(
            issue_key=issue_key,
            summary=summary,
            root_cause=root_cause,
            proposed_changes=proposed_changes,
            affected_files=affected_files,
            risk_level=risk_level,
            tests_to_run=tests_to_run,
            rationale=rationale,
            confidence=confidence,
        )

    def to_dict(self) -> dict[str, Any]:
        return to_jsonable(self)


@dataclass
class TestResult:
    __test__ = False  # Not a pytest test class.

    command: list[str]
    exit_code: int | None
    passed: bool
    output: str
    error: str | None = None
    timed_out: bool = False
    duration_seconds: float = 0.0


@dataclass
class TestSuiteResult:
    __test__ = False  # Not a pytest test class.

    results: list[TestResult]
    passed: bool
    error: str | None = None


@dataclass
class SonarScanResult:
    success: bool
    exit_code: int | None
    task_id: str | None
    dashboard_url: str | None
    stdout: str
    stderr: str
    error: str | None = None


@dataclass
class SonarVerificationResult:
    passed: bool
    issue_resolved: bool
    issue_found: bool | None = None
    issue_status: str | None = None
    ce_task_status: str | None = None
    quality_gate_status: str | None = None
    baseline_quality_gate: str | None = None
    scan_success: bool = False
    error: str | None = None


@dataclass
class ValidationOutcome:
    passed: bool
    test_suite: TestSuiteResult
    sonar_verification: SonarVerificationResult | None = None
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RollbackResult:
    restored: bool
    reason: str


@dataclass(frozen=True)
class DiffPolicyDecision:
    ok: bool
    reason: str | None
    changed_files: list[str]
    diff_line_count: int


@dataclass
class ExecutionRecord:
    run_id: str
    issue_key: str
    outcome: Outcome
    started_at: str
    finished_at: str
    error: str | None = None
    recommendation: dict[str, Any] | None = None
    change_summary: dict[str, Any] | None = None
    test_results: list[TestResult] = field(default_factory=list)
    sonar_verification: SonarVerificationResult | None = None
    restored: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "issue_key": self.issue_key,
            "outcome": self.outcome.value,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
            "recommendation": to_jsonable(self.recommendation),
            "change_summary": to_jsonable(self.change_summary),
            "test_results": [
                to_jsonable(result) for result in self.test_results
            ],
            "sonar_verification": to_jsonable(
                self.sonar_verification
            ),
            "restored": self.restored,
            "metadata": to_jsonable(self.metadata),
        }
