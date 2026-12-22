import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from src.orchestrator.models import SonarIssue, SourceContext
from src.remediation.omega_analysis import (
    OmegaAnalysisError,
    OmegaAnalyzer,
)


class TestOmegaAnalyzer(unittest.TestCase):

    def setUp(self):
        self.runner = Mock()
        self.target_repo = Path("/tmp/repositories/test-repo")
        self.repositories_root = Path("/tmp/repositories")
        self.analyzer = OmegaAnalyzer(
            self.runner,
            target_repo=self.target_repo,
            repositories_root=self.repositories_root,
        )
        self.issue = SonarIssue(
            key="issue-1",
            rule="python:S1234",
            severity="MAJOR",
            issue_type="CODE_SMELL",
            component="project:project/app.py",
            project="project",
            message="Unused variable",
            relative_path="project/app.py",
            line=12,
            effort="5min",
        )
        self.context = SourceContext(
            file_path="project/app.py",
            start_line=10,
            end_line=14,
            content="line10\nline11\nline12\nline13\nline14",
            total_lines=20,
            sha256="a" * 64,
        )

    def valid_payload(self, **overrides):
        payload = {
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
        payload.update(overrides)
        return payload

    def test_build_prompt_includes_issue_context_and_schema(self):
        prompt = self.analyzer.build_prompt(
            self.issue,
            self.context,
        )

        self.assertIn("issue-1", prompt)
        self.assertIn("Unused variable", prompt)
        self.assertIn("Target repository: test-repo", prompt)
        self.assertIn(
            "Affected file (relative to target repository): project/app.py",
            prompt,
        )
        self.assertIn("paths relative to the target repository", prompt)
        self.assertIn("12: line12", prompt)
        self.assertIn("Do not modify", prompt)
        self.assertIn("affected_files", prompt)
        self.assertIn("risk_level", prompt)
        self.assertIn("Do not wrap the JSON", prompt)

    def test_build_prompt_truncates_long_context(self):
        analyzer = OmegaAnalyzer(
            self.runner,
            target_repo=self.target_repo,
            repositories_root=self.repositories_root,
            max_context_chars=20,
        )

        prompt = analyzer.build_prompt(self.issue, self.context)

        self.assertIn("[context truncated]", prompt)

    def test_analyze_parses_valid_json(self):
        self.runner.run.return_value = SimpleNamespace(
            success=True,
            content=json.dumps(self.valid_payload()),
            error=None,
        )

        recommendation = self.analyzer.analyze(
            self.issue,
            self.context,
        )

        self.assertEqual(recommendation.issue_key, "issue-1")
        self.assertEqual(
            recommendation.affected_files,
            ["project/app.py"],
        )
        self.assertIn("issue-1", self.runner.run.call_args.args[0])

    def test_analyze_parses_markdown_fenced_json(self):
        self.runner.run.return_value = SimpleNamespace(
            success=True,
            content=(
                "```json\n"
                + json.dumps(self.valid_payload())
                + "\n```"
            ),
            error=None,
        )

        recommendation = self.analyzer.analyze(
            self.issue,
            self.context,
        )

        self.assertEqual(recommendation.issue_key, "issue-1")

    def test_analyze_normalizes_windows_separators(self):
        self.runner.run.return_value = SimpleNamespace(
            success=True,
            content=json.dumps(
                self.valid_payload(
                    affected_files=[r"project\app.py"]
                )
            ),
            error=None,
        )

        recommendation = self.analyzer.analyze(
            self.issue,
            self.context,
        )

        self.assertEqual(
            recommendation.affected_files,
            ["project/app.py"],
        )

    def test_analyze_redacts_runner_error(self):
        self.runner.run.return_value = SimpleNamespace(
            success=False,
            content="",
            error="Authorization: Bearer super-secret-token",
        )

        with self.assertRaises(OmegaAnalysisError) as caught:
            self.analyzer.analyze(self.issue, self.context)

        self.assertNotIn("super-secret-token", str(caught.exception))
        self.assertIn("REDACTED", str(caught.exception))

    def test_analyze_rejects_empty_content(self):
        self.runner.run.return_value = SimpleNamespace(
            success=True,
            content="   ",
            error=None,
        )

        with self.assertRaises(OmegaAnalysisError):
            self.analyzer.analyze(self.issue, self.context)

    def test_analyze_rejects_invalid_json(self):
        self.runner.run.return_value = SimpleNamespace(
            success=True,
            content="not json",
            error=None,
        )

        with self.assertRaises(OmegaAnalysisError):
            self.analyzer.analyze(self.issue, self.context)

    def test_analyze_rejects_invalid_schema(self):
        payload = self.valid_payload()
        del payload["summary"]
        self.runner.run.return_value = SimpleNamespace(
            success=True,
            content=json.dumps(payload),
            error=None,
        )

        with self.assertRaises(OmegaAnalysisError):
            self.analyzer.analyze(self.issue, self.context)

    def test_analyze_rejects_issue_key_mismatch(self):
        self.runner.run.return_value = SimpleNamespace(
            success=True,
            content=json.dumps(
                self.valid_payload(issue_key="different-issue")
            ),
            error=None,
        )

        with self.assertRaises(OmegaAnalysisError):
            self.analyzer.analyze(self.issue, self.context)

    def test_analyze_rejects_unsafe_affected_files(self):
        unsafe_paths = [
            "../outside.py",
            "/etc/passwd",
            ".env",
            "secrets/token.txt",
            "private.key",
        ]

        for path in unsafe_paths:
            with self.subTest(path=path):
                self.runner.run.return_value = SimpleNamespace(
                    success=True,
                    content=json.dumps(
                        self.valid_payload(
                            affected_files=[path]
                        )
                    ),
                    error=None,
                )

                with self.assertRaises(OmegaAnalysisError):
                    self.analyzer.analyze(
                        self.issue,
                        self.context,
                    )

    def test_constructor_validation(self):
        with self.assertRaises(ValueError):
            OmegaAnalyzer(
                self.runner,
                target_repo=self.target_repo,
                max_context_chars=0,
            )


if __name__ == "__main__":
    unittest.main()
