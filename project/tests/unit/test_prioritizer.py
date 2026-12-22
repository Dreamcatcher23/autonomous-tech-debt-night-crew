import unittest

from src.orchestrator.models import SonarIssue
from src.remediation.prioritizer import (
    IssuePrioritizer,
    complexity_penalty,
    parse_effort_minutes,
)


def make_issue(
    key: str,
    severity: str,
    effort: str | None = "5min",
    status: str = "OPEN",
) -> SonarIssue:
    return SonarIssue(
        key=key,
        rule="python:S1234",
        severity=severity,
        issue_type="CODE_SMELL",
        component="project:app.py",
        project="project",
        message="Test issue",
        relative_path="app.py",
        line=1,
        status=status,
        effort=effort,
    )


class TestEffortParsing(unittest.TestCase):

    def test_parses_sonarqube_effort_units(self):
        cases = {
            "5min": (5, False),
            "1h": (60, False),
            "1h30min": (90, False),
            "2d": (960, False),
            "2d4h": (1200, False),
        }

        for effort, expected in cases.items():
            with self.subTest(effort=effort):
                self.assertEqual(
                    parse_effort_minutes(effort),
                    expected,
                )

    def test_missing_or_invalid_effort_uses_estimate(self):
        for effort in (None, "", "unknown", "0min"):
            with self.subTest(effort=effort):
                self.assertEqual(
                    parse_effort_minutes(effort),
                    (60, True),
                )

    def test_complexity_penalty_is_bounded(self):
        self.assertGreaterEqual(complexity_penalty(0), 0.0)
        self.assertLessEqual(complexity_penalty(100_000), 40.0)
        self.assertLess(
            complexity_penalty(5),
            complexity_penalty(600),
        )


class TestIssuePrioritizer(unittest.TestCase):

    def setUp(self):
        self.prioritizer = IssuePrioritizer()

    def test_filters_resolved_issues(self):
        issues = [
            make_issue("open", "MAJOR", status="OPEN"),
            make_issue("resolved", "BLOCKER", status="RESOLVED"),
            make_issue("closed", "CRITICAL", status="CLOSED"),
        ]

        result = self.prioritizer.filter_unresolved(issues)

        self.assertEqual([issue.key for issue in result], ["open"])

    def test_orders_by_severity(self):
        issues = [
            make_issue("info", "INFO"),
            make_issue("minor", "MINOR"),
            make_issue("major", "MAJOR"),
            make_issue("critical", "CRITICAL"),
            make_issue("blocker", "BLOCKER"),
        ]

        ranked = self.prioritizer.prioritize(issues)

        self.assertEqual(
            [item.issue.key for item in ranked],
            ["blocker", "critical", "major", "minor", "info"],
        )

    def test_lower_effort_ranks_higher_within_same_severity(self):
        issues = [
            make_issue("slow", "MAJOR", effort="2d"),
            make_issue("fast", "MAJOR", effort="5min"),
        ]

        ranked = self.prioritizer.prioritize(issues)

        self.assertEqual(
            [item.issue.key for item in ranked],
            ["fast", "slow"],
        )
        self.assertGreater(ranked[0].score, ranked[1].score)

    def test_resolved_issues_are_excluded_from_prioritization(self):
        issues = [
            make_issue("resolved", "BLOCKER", status="RESOLVED"),
            make_issue("open", "MINOR", status="OPEN"),
        ]

        ranked = self.prioritizer.prioritize(issues)

        self.assertEqual(
            [item.issue.key for item in ranked],
            ["open"],
        )

    def test_unknown_severity_uses_default_weight(self):
        ranked = self.prioritizer.prioritize(
            [make_issue("unknown", "UNKNOWN")]
        )

        self.assertEqual(ranked[0].severity_weight, 50)

    def test_ties_are_deterministic_by_issue_key(self):
        issues = [
            make_issue("b", "MAJOR"),
            make_issue("a", "MAJOR"),
        ]

        ranked = self.prioritizer.prioritize(issues)

        self.assertEqual(
            [item.issue.key for item in ranked],
            ["a", "b"],
        )


if __name__ == "__main__":
    unittest.main()
