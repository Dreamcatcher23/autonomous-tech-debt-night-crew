import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.orchestrator.models import (
    RemediationRecommendation,
    SonarIssue,
    SourceContext,
)
from src.remediation.tirion_execution import (
    TirionRemediationError,
    TirionRemediator,
)


class FakeRunner:

    def __init__(self, workspace: Path, action):
        self.workspace = Path(workspace).resolve()
        self.action = action
        self.prompts: list[str] = []

    def run(self, prompt: str):
        self.prompts.append(prompt)
        return self.action()


def write_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def make_issue(relative_path: str = "app.py") -> SonarIssue:
    return SonarIssue(
        key="issue-1",
        rule="python:S1234",
        severity="MAJOR",
        issue_type="CODE_SMELL",
        component=f"project:{relative_path}",
        project="project",
        message="Unused variable",
        relative_path=relative_path,
        line=2,
        effort="5min",
    )


def make_context(relative_path: str = "app.py") -> SourceContext:
    return SourceContext(
        file_path=relative_path,
        start_line=1,
        end_line=3,
        content="def f():\n    x = 1\n    return x",
        total_lines=3,
        sha256="a" * 64,
    )


def make_recommendation(
    affected_files: list[str] | None = None,
) -> RemediationRecommendation:
    return RemediationRecommendation(
        issue_key="issue-1",
        summary="Remove unused variable",
        root_cause="Variable is never read.",
        proposed_changes=["Remove the unused assignment."],
        affected_files=affected_files or ["app.py"],
        risk_level="low",
        tests_to_run=["pytest -q"],
        rationale="Safe cleanup.",
        confidence=0.9,
    )


class TestTirionRemediator(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_directory.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.backup_root = self.base / "backups"
        write_file(
            self.repo / "app.py",
            "def f():\n    x = 1\n    return x\n",
        )
        write_file(self.repo / "other.py", "other = True\n")

    def tearDown(self):
        self.temp_directory.cleanup()

    def make_remediator(
        self,
        action,
        **overrides,
    ) -> tuple[TirionRemediator, FakeRunner]:
        runner = FakeRunner(self.repo, action)
        values = {
            "backup_root": self.backup_root,
            "max_files": 1,
            "max_diff_lines": 10,
        }
        values.update(overrides)
        return (
            TirionRemediator(
                runner,
                self.repo,
                **values,
            ),
            runner,
        )

    def test_successful_remediation_is_accepted(self):
        def action():
            write_file(
                self.repo / "app.py",
                "def f():\n    return 1\n",
            )
            return SimpleNamespace(
                success=True,
                exit_code=0,
                session_id="session-1",
                error=None,
            )

        remediator, runner = self.make_remediator(action)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )

        self.assertTrue(attempt.runner_success)
        self.assertTrue(attempt.change_control_ok)
        self.assertEqual(attempt.changed_files, ["app.py"])
        self.assertFalse(attempt.restored)
        self.assertIsNotNone(attempt.backup_repo)
        self.assertIn("x = 1", attempt.diff_text)
        self.assertIn("return 1", attempt.diff_text)
        self.assertIn("Allowed files", runner.prompts[0])
        self.assertIn("app.py", runner.prompts[0])
        self.assertIn("Do not run destructive git commands", runner.prompts[0])
        self.assertIn("return 1", (self.repo / "app.py").read_text(encoding="utf-8"))

    def test_unrelated_file_change_is_rejected_and_restored(self):
        def action():
            write_file(
                self.repo / "app.py",
                "def f():\n    return 1\n",
            )
            write_file(self.repo / "other.py", "changed = True\n")
            return SimpleNamespace(
                success=True,
                exit_code=0,
                session_id="session-1",
                error=None,
            )

        remediator, _ = self.make_remediator(action, max_files=2)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )

        self.assertFalse(attempt.change_control_ok)
        self.assertIn("Unrelated files", attempt.change_control_reason)
        self.assertTrue(attempt.restored)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            "def f():\n    x = 1\n    return x\n",
        )
        self.assertEqual(
            (self.repo / "other.py").read_text(encoding="utf-8"),
            "other = True\n",
        )

    def test_too_many_files_is_rejected_and_restored(self):
        def action():
            write_file(self.repo / "app.py", "def f():\n    return 1\n")
            write_file(self.repo / "other.py", "changed = True\n")
            return SimpleNamespace(
                success=True,
                exit_code=0,
                session_id="session-1",
                error=None,
            )

        remediator, _ = self.make_remediator(action, max_files=1)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(
                affected_files=["app.py", "other.py"]
            ),
            make_context(),
        )

        self.assertFalse(attempt.change_control_ok)
        self.assertIn("Too many files", attempt.change_control_reason)
        self.assertTrue(attempt.restored)
        self.assertEqual(
            (self.repo / "other.py").read_text(encoding="utf-8"),
            "other = True\n",
        )

    def test_diff_too_large_is_rejected_and_restored(self):
        def action():
            write_file(
                self.repo / "app.py",
                "def f():\n    return 1\n    # extra\n",
            )
            return SimpleNamespace(
                success=True,
                exit_code=0,
                session_id="session-1",
                error=None,
            )

        remediator, _ = self.make_remediator(
            action,
            max_diff_lines=1,
        )
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )

        self.assertFalse(attempt.change_control_ok)
        self.assertIn("Diff is too large", attempt.change_control_reason)
        self.assertTrue(attempt.restored)

    def test_no_changes_is_rejected(self):
        def action():
            return SimpleNamespace(
                success=True,
                exit_code=0,
                session_id="session-1",
                error=None,
            )

        remediator, _ = self.make_remediator(action)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )

        self.assertFalse(attempt.change_control_ok)
        self.assertIn("No changes", attempt.change_control_reason)
        self.assertFalse(attempt.restored)

    def test_tirion_failure_restores_partial_changes(self):
        def action():
            write_file(self.repo / "app.py", "partial change\n")
            return SimpleNamespace(
                success=False,
                exit_code=1,
                session_id="session-1",
                error="Tirion failed.",
            )

        remediator, _ = self.make_remediator(action)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )

        self.assertFalse(attempt.runner_success)
        self.assertFalse(attempt.change_control_ok)
        self.assertTrue(attempt.restored)
        self.assertIn("Tirion failed", attempt.runner_error)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            "def f():\n    x = 1\n    return x\n",
        )

    def test_tirion_exception_restores_and_redacts(self):
        def action():
            write_file(self.repo / "app.py", "partial change\n")
            raise RuntimeError(
                "Authorization: Bearer super-secret-token"
            )

        remediator, _ = self.make_remediator(action)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )

        self.assertFalse(attempt.runner_success)
        self.assertTrue(attempt.restored)
        self.assertIn("Tirion execution error", attempt.runner_error)
        self.assertNotIn("super-secret-token", attempt.runner_error)
        self.assertIn("REDACTED", attempt.runner_error)

    def test_sensitive_affected_file_is_rejected(self):
        def action():
            return SimpleNamespace(success=True)

        remediator, _ = self.make_remediator(action)

        with self.assertRaises(TirionRemediationError):
            remediator.execute(
                make_issue(),
                make_recommendation(affected_files=[".env"]),
                make_context(),
            )

    def test_runner_workspace_mismatch_is_rejected(self):
        other_repo = self.base / "other-repo"
        other_repo.mkdir()
        runner = FakeRunner(other_repo, lambda: SimpleNamespace(success=True))

        with self.assertRaises(TirionRemediationError):
            TirionRemediator(
                runner,
                self.repo,
                backup_root=self.backup_root,
            )

    def test_rollback_restores_successful_attempt(self):
        def action():
            write_file(self.repo / "app.py", "def f():\n    return 1\n")
            return SimpleNamespace(
                success=True,
                exit_code=0,
                session_id="session-1",
                error=None,
            )

        remediator, _ = self.make_remediator(action)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )

        result = remediator.rollback(attempt)

        self.assertTrue(result.restored)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            "def f():\n    x = 1\n    return x\n",
        )

    def test_rollback_refuses_concurrent_change(self):
        def action():
            write_file(self.repo / "app.py", "def f():\n    return 1\n")
            return SimpleNamespace(
                success=True,
                exit_code=0,
                session_id="session-1",
                error=None,
            )

        remediator, _ = self.make_remediator(action)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )
        write_file(self.repo / "app.py", "concurrent change\n")

        result = remediator.rollback(attempt)

        self.assertFalse(result.restored)
        self.assertIn("changed after", result.reason)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            "concurrent change\n",
        )

    def test_summary_contains_audit_fields(self):
        def action():
            write_file(self.repo / "app.py", "def f():\n    return 1\n")
            return SimpleNamespace(
                success=True,
                exit_code=0,
                session_id="session-1",
                error=None,
            )

        remediator, _ = self.make_remediator(action)
        attempt = remediator.execute(
            make_issue(),
            make_recommendation(),
            make_context(),
        )
        summary = attempt.summary()

        self.assertTrue(summary["change_control_ok"])
        self.assertEqual(summary["changed_files"], ["app.py"])
        self.assertIn("diff_text", summary)
        self.assertIn("restored", summary)


if __name__ == "__main__":
    unittest.main()
