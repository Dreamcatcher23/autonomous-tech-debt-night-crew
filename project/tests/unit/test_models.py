import unittest

from src.orchestrator.models import (
    ExecutionRecord,
    Outcome,
    RemediationRecommendation,
    SonarIssue,
    TestResult,
    to_jsonable,
)


class TestSonarIssue(unittest.TestCase):

    def test_parses_sonarqube_issue(self):
        issue = SonarIssue.from_sonar(
            {
                "key": "issue-1",
                "rule": "python:S1234",
                "severity": "major",
                "type": "CODE_SMELL",
                "component": "project-key:project/app.py",
                "project": "project-key",
                "message": "Unused variable",
                "line": "12",
                "status": "OPEN",
                "effort": "5min",
                "tags": ["clean-code"],
            }
        )

        self.assertEqual(issue.key, "issue-1")
        self.assertEqual(issue.severity, "MAJOR")
        self.assertEqual(issue.relative_path, "project/app.py")
        self.assertEqual(issue.line, 12)
        self.assertTrue(issue.is_unresolved)
        self.assertEqual(issue.tags, ("clean-code",))

    def test_missing_key_is_rejected(self):
        with self.assertRaises(ValueError):
            SonarIssue.from_sonar({"component": "project:app.py"})

    def test_resolved_status(self):
        issue = SonarIssue.from_sonar(
            {
                "key": "issue-2",
                "component": "project:app.py",
                "status": "RESOLVED",
            }
        )

        self.assertTrue(issue.is_resolved)
        self.assertFalse(issue.is_unresolved)


class TestRemediationRecommendation(unittest.TestCase):

    def test_valid_recommendation(self):
        recommendation = RemediationRecommendation.from_dict(
            {
                "issue_key": "issue-1",
                "summary": "Remove unused variable",
                "root_cause": "Variable is never read.",
                "proposed_changes": ["Delete unused assignment."],
                "affected_files": ["project/app.py"],
                "risk_level": "low",
                "tests_to_run": ["pytest -q"],
                "rationale": "Safe cleanup.",
                "confidence": 0.9,
            }
        )

        self.assertEqual(recommendation.issue_key, "issue-1")
        self.assertEqual(recommendation.risk_level, "low")
        self.assertEqual(recommendation.confidence, 0.9)

    def test_rejects_invalid_recommendations(self):
        valid = {
            "issue_key": "issue-1",
            "summary": "Summary",
            "root_cause": "Cause",
            "proposed_changes": ["Change"],
            "affected_files": [],
            "risk_level": "low",
            "tests_to_run": [],
            "rationale": "Rationale",
        }

        invalid_cases = [
            {**valid, "proposed_changes": []},
            {**valid, "risk_level": "extreme"},
            {**valid, "confidence": 2},
            {**valid, "summary": ""},
            {key: value for key, value in valid.items() if key != "issue_key"},
        ]

        for payload in invalid_cases:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    RemediationRecommendation.from_dict(payload)


class TestExecutionRecord(unittest.TestCase):

    def test_serializes_nested_values(self):
        record = ExecutionRecord(
            run_id="run-1",
            issue_key="issue-1",
            outcome=Outcome.ACCEPTED,
            started_at="2026-01-01T00:00:00+00:00",
            finished_at="2026-01-01T00:01:00+00:00",
            test_results=[
                TestResult(
                    command=["pytest", "-q"],
                    exit_code=0,
                    passed=True,
                    output="1 passed",
                )
            ],
        )

        data = record.to_dict()

        self.assertEqual(data["outcome"], "accepted")
        self.assertEqual(data["test_results"][0]["passed"], True)

    def test_to_jsonable_handles_enum_and_tuple(self):
        data = to_jsonable(
            {"outcome": Outcome.REJECTED, "items": (1, 2)}
        )

        self.assertEqual(data, {"outcome": "rejected", "items": [1, 2]})


if __name__ == "__main__":
    unittest.main()
