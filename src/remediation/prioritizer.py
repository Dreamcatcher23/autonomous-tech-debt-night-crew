from __future__ import annotations

import re
from collections.abc import Iterable

from src.orchestrator.models import (
    PrioritizedIssue,
    SonarIssue,
)


SEVERITY_WEIGHTS: dict[str, int] = {
    "BLOCKER": 100,
    "CRITICAL": 80,
    "MAJOR": 60,
    "MINOR": 30,
    "INFO": 10,
}

DEFAULT_SEVERITY_WEIGHT = 50
DEFAULT_EFFORT_MINUTES = 60
MAX_COMPLEXITY_PENALTY = 40.0

_EFFORT_TOKEN = re.compile(
    r"(\d+(?:\.\d+)?)\s*(min|h|d)",
    re.IGNORECASE,
)


def parse_effort_minutes(effort: str | None) -> tuple[int, bool]:
    """Parse SonarQube effort strings into minutes.

    Returns ``(minutes, estimated)`` where ``estimated`` is True when no
    usable effort value was available.
    """

    if not effort or not effort.strip():
        return DEFAULT_EFFORT_MINUTES, True

    matches = _EFFORT_TOKEN.findall(effort)

    if not matches:
        return DEFAULT_EFFORT_MINUTES, True

    total_minutes = 0.0

    for value_text, unit in matches:
        value = float(value_text)
        normalized_unit = unit.lower()

        if normalized_unit == "min":
            total_minutes += value
        elif normalized_unit == "h":
            total_minutes += value * 60.0
        elif normalized_unit == "d":
            total_minutes += value * 8.0 * 60.0

    if total_minutes <= 0:
        return DEFAULT_EFFORT_MINUTES, True

    return max(1, int(round(total_minutes))), False


def complexity_penalty(effort_minutes: int) -> float:
    """Return a bounded penalty that favors lower-effort fixes."""

    return min(
        MAX_COMPLEXITY_PENALTY,
        max(0.0, effort_minutes / 30.0),
    )


class IssuePrioritizer:
    """Filter unresolved SonarQube issues and rank them safely."""

    def filter_unresolved(
        self,
        issues: Iterable[SonarIssue],
    ) -> list[SonarIssue]:
        return [issue for issue in issues if issue.is_unresolved]

    def prioritize(
        self,
        issues: Iterable[SonarIssue],
    ) -> list[PrioritizedIssue]:
        prioritized: list[PrioritizedIssue] = []

        for issue in self.filter_unresolved(issues):
            severity_weight = SEVERITY_WEIGHTS.get(
                issue.severity.upper(),
                DEFAULT_SEVERITY_WEIGHT,
            )
            effort_minutes, estimated = parse_effort_minutes(
                issue.effort
            )
            penalty = complexity_penalty(effort_minutes)
            score = max(0.0, severity_weight - penalty)

            prioritized.append(
                PrioritizedIssue(
                    issue=issue,
                    score=score,
                    severity_weight=severity_weight,
                    effort_minutes=effort_minutes,
                    complexity_penalty=penalty,
                    estimated_effort=estimated,
                )
            )

        prioritized.sort(
            key=lambda item: (
                -item.score,
                -item.severity_weight,
                item.effort_minutes,
                item.issue.key,
            )
        )

        return prioritized
