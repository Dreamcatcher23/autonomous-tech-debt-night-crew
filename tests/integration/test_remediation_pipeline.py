import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from src.integrations.sonarqube import SonarQubeResult
from src.orchestrator.config import PipelineConfig
from src.orchestrator.models import (
    Outcome,
    RemediationRecommendation,
    RollbackResult,
    SonarScanResult,
    SonarVerificationResult,
    SourceContext,
    TestResult,
    TestSuiteResult,
    ValidationOutcome,
)
from src.orchestrator.pipeline import RemediationPipeline, PipelineError
from src.reliability.deduplication import issue_fingerprint
from src.reliability.limits import ExecutionDeadline
from src.reliability.shutdown import ShutdownController
from src.remediation.validation import TestRunner
from src.storage.sqlite_store import SQLiteExecutionStore


def write_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def make_raw_issue(
    key: str = "issue-1",
    severity: str = "MAJOR",
    relative_path: str = "app.py",
    line: int = 2,
    status: str = "OPEN",
) -> dict:
    return {
        "key": key,
        "rule": "python:S1481",
        "severity": severity,
        "type": "CODE_SMELL",
        "component": f"project:{relative_path}",
        "project": "project",
        "message": "Unused variable",
        "line": line,
        "status": status,
        "effort": "5min",
    }


def make_recommendation_payload(
    issue_key: str = "issue-1",
    affected_files: list[str] | None = None,
) -> dict:
    return {
        "issue_key": issue_key,
        "summary": "Remove unused variable",
        "root_cause": "Variable is never read.",
        "proposed_changes": ["Remove the unused assignment."],
        "affected_files": affected_files or ["app.py"],
        "risk_level": "low",
        "tests_to_run": ["pytest -q"],
        "rationale": "Safe cleanup.",
        "confidence": 0.9,
    }


def make_recommendation(
    issue_key: str = "issue-1",
) -> RemediationRecommendation:
    return RemediationRecommendation.from_dict(
        make_recommendation_payload(issue_key)
    )


def make_context(relative_path: str = "app.py") -> SourceContext:
    return SourceContext(
        file_path=relative_path,
        start_line=1,
        end_line=3,
        content="def f():\n    unused = 100\n    return 0",
        total_lines=3,
        sha256="a" * 64,
    )


def make_sonar_client(
    issues: list[dict],
    *,
    quality_gate: str = "OK",
    issue_status: str = "RESOLVED",
    issue_found: bool = True,
) -> Mock:
    client = Mock()
    client.get_unresolved_issues.return_value = SonarQubeResult(
        success=True,
        data={
            "issues": issues,
            "total": len(issues),
            "pages_fetched": 1,
        },
    )
    client.get_quality_gate.return_value = SonarQubeResult(
        success=True,
        data={"status": quality_gate},
    )
    client.wait_for_ce_task.return_value = SonarQubeResult(
        success=True,
        data={"status": "SUCCESS"},
    )
    client.get_issue.return_value = SonarQubeResult(
        success=True,
        data={
            "found": issue_found,
            "issue": (
                {"status": issue_status}
                if issue_found
                else None
            ),
        },
    )
    return client


class FakeOmegaRunner:

    def __init__(self, content: str):
        self.content = content
        self.prompts: list[str] = []

    def run(self, prompt: str):
        self.prompts.append(prompt)
        return SimpleNamespace(
            success=True,
            content=self.content,
            error=None,
        )


class FakeTirionRunner:

    def __init__(self, workspace: Path, action):
        self.workspace = Path(workspace).resolve()
        self.action = action
        self.prompts: list[str] = []

    def run(self, prompt: str):
        self.prompts.append(prompt)
        return self.action()


class FakeScanner:

    def __init__(self, result: SonarScanResult):
        self.result = result
        self.calls = 0

    def run(self):
        self.calls += 1
        return self.result


class FakeAttempt:

    def __init__(
        self,
        *,
        change_control_ok: bool = True,
        change_control_reason: str | None = None,
        runner_error: str | None = None,
        restored: bool = False,
    ) -> None:
        self.change_control_ok = change_control_ok
        self.change_control_reason = change_control_reason
        self.runner_error = runner_error
        self.restored = restored

    def summary(self) -> dict:
        return {
            "change_control_ok": self.change_control_ok,
            "change_control_reason": self.change_control_reason,
            "changed_files": ["app.py"] if self.change_control_ok else [],
            "diff_text": "diff",
            "diff_line_count": 1,
            "restored": self.restored,
        }


class TestRemediationPipelineEndToEndMocked(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_directory.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.original_source = (
            "def f():\n    unused = 100\n    return 0\n"
        )
        write_file(self.repo / "app.py", self.original_source)

    def tearDown(self):
        self.temp_directory.cleanup()

    def make_config(self, **overrides) -> PipelineConfig:
        values = {
            "target_repo": self.repo,
            "backup_root": self.base / "backups",
            "db_path": self.base / "nightcrew.db",
            "test_command": (
                sys.executable,
                "-c",
                "import app; assert app.f() == 1",
            ),
            "scanner_command": ("pysonar",),
            "ce_wait_timeout": 5,
            "ce_poll_interval": 0.1,
            "test_timeout": 10,
            "max_files_changed": 1,
            "max_diff_lines": 10,
            "retry_base_delay": 0.0,
            "retry_jitter": 0.0,
        }
        values.update(overrides)
        return PipelineConfig(**values)

    def fix_action(self):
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

        return action

    def test_full_pipeline_accepts_and_persists_remediation(self):
        config = self.make_config()
        sonarqube = make_sonar_client([make_raw_issue()])
        omega_runner = FakeOmegaRunner(
            json.dumps(make_recommendation_payload())
        )
        tirion_runner = FakeTirionRunner(
            self.repo,
            self.fix_action(),
        )
        scanner = FakeScanner(
            SonarScanResult(
                success=True,
                exit_code=0,
                task_id="task-1",
                dashboard_url=None,
                stdout="",
                stderr="",
            )
        )
        store = SQLiteExecutionStore(config.db_path)
        pipeline = RemediationPipeline(
            config,
            sonarqube_client=sonarqube,
            omega_runner=omega_runner,
            tirion_runner=tirion_runner,
            scanner=scanner,
            store=store,
            test_runner=TestRunner(self.repo, timeout=10),
        )

        records = pipeline.run_once()

        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.outcome, Outcome.ACCEPTED)
        self.assertIsNone(record.error)
        self.assertFalse(record.restored)
        self.assertEqual(
            record.change_summary["changed_files"],
            ["app.py"],
        )
        self.assertIn(
            "unused = 100",
            record.change_summary["diff_text"],
        )
        self.assertIn(
            "return 1",
            record.change_summary["diff_text"],
        )
        self.assertTrue(record.sonar_verification.passed)
        self.assertEqual(
            record.sonar_verification.issue_status,
            "RESOLVED",
        )
        self.assertEqual(len(record.test_results), 1)
        self.assertTrue(record.test_results[0].passed)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            "def f():\n    return 1\n",
        )
        self.assertIn("Unused variable", omega_runner.prompts[0])
        self.assertIn("Allowed files", tirion_runner.prompts[0])
        self.assertEqual(scanner.calls, 1)
        sonarqube.get_unresolved_issues.assert_called_once_with(
            page_size=100,
            max_pages=50,
        )
        sonarqube.get_issue.assert_called_once_with("issue-1")
        executions = store.get_executions(record.run_id)
        self.assertEqual(len(executions), 1)
        self.assertEqual(executions[0]["outcome"], "accepted")
        run = store.get_run(record.run_id)
        self.assertEqual(run["status"], "completed")

    def test_failed_tests_reject_and_restore(self):
        config = self.make_config(
            test_command=(
                sys.executable,
                "-c",
                "import app; assert app.f() == 999",
            )
        )
        sonarqube = make_sonar_client([make_raw_issue()])
        omega_runner = FakeOmegaRunner(
            json.dumps(make_recommendation_payload())
        )
        tirion_runner = FakeTirionRunner(
            self.repo,
            self.fix_action(),
        )
        scanner = FakeScanner(
            SonarScanResult(
                success=True,
                exit_code=0,
                task_id="task-1",
                dashboard_url=None,
                stdout="",
                stderr="",
            )
        )
        store = SQLiteExecutionStore(config.db_path)
        pipeline = RemediationPipeline(
            config,
            sonarqube_client=sonarqube,
            omega_runner=omega_runner,
            tirion_runner=tirion_runner,
            scanner=scanner,
            store=store,
            test_runner=TestRunner(self.repo, timeout=10),
        )

        records = pipeline.run_once()

        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.outcome, Outcome.REJECTED)
        self.assertTrue(record.restored)
        self.assertIn("Test command exited with code 1", record.error)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            self.original_source,
        )
        self.assertEqual(scanner.calls, 0)
        sonarqube.get_issue.assert_not_called()
        self.assertEqual(
            store.get_run(record.run_id)["status"],
            "completed",
        )

    def test_unresolved_issue_rejects_and_restores(self):
        config = self.make_config()
        sonarqube = make_sonar_client(
            [make_raw_issue()],
            issue_status="OPEN",
        )
        omega_runner = FakeOmegaRunner(
            json.dumps(make_recommendation_payload())
        )
        tirion_runner = FakeTirionRunner(
            self.repo,
            self.fix_action(),
        )
        scanner = FakeScanner(
            SonarScanResult(
                success=True,
                exit_code=0,
                task_id="task-1",
                dashboard_url=None,
                stdout="",
                stderr="",
            )
        )
        store = SQLiteExecutionStore(config.db_path)
        pipeline = RemediationPipeline(
            config,
            sonarqube_client=sonarqube,
            omega_runner=omega_runner,
            tirion_runner=tirion_runner,
            scanner=scanner,
            store=store,
            test_runner=TestRunner(self.repo, timeout=10),
        )

        records = pipeline.run_once()

        record = records[0]
        self.assertEqual(record.outcome, Outcome.REJECTED)
        self.assertTrue(record.restored)
        self.assertFalse(record.sonar_verification.passed)
        self.assertIn("still OPEN", record.error)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            self.original_source,
        )

    def test_unrelated_file_change_rejects_and_restores(self):
        write_file(self.repo / "other.py", "other = True\n")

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

        config = self.make_config(max_files_changed=2)
        sonarqube = make_sonar_client([make_raw_issue()])
        omega_runner = FakeOmegaRunner(
            json.dumps(make_recommendation_payload())
        )
        tirion_runner = FakeTirionRunner(self.repo, action)
        scanner = FakeScanner(
            SonarScanResult(
                success=True,
                exit_code=0,
                task_id="task-1",
                dashboard_url=None,
                stdout="",
                stderr="",
            )
        )
        store = SQLiteExecutionStore(config.db_path)
        pipeline = RemediationPipeline(
            config,
            sonarqube_client=sonarqube,
            omega_runner=omega_runner,
            tirion_runner=tirion_runner,
            scanner=scanner,
            store=store,
            test_runner=TestRunner(self.repo, timeout=10),
        )

        records = pipeline.run_once()

        record = records[0]
        self.assertEqual(record.outcome, Outcome.REJECTED)
        self.assertTrue(record.restored)
        self.assertIn("Unrelated files", record.error)
        self.assertEqual(scanner.calls, 0)
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            self.original_source,
        )
        self.assertEqual(
            (self.repo / "other.py").read_text(encoding="utf-8"),
            "other = True\n",
        )

    def test_dry_run_does_not_invoke_tirion(self):
        config = self.make_config(dry_run=True)
        sonarqube = make_sonar_client([make_raw_issue()])
        omega_runner = FakeOmegaRunner(
            json.dumps(make_recommendation_payload())
        )
        tirion_runner = FakeTirionRunner(
            self.repo,
            self.fix_action(),
        )
        store = SQLiteExecutionStore(config.db_path)
        pipeline = RemediationPipeline(
            config,
            sonarqube_client=sonarqube,
            omega_runner=omega_runner,
            tirion_runner=tirion_runner,
            store=store,
            test_runner=TestRunner(self.repo, timeout=10),
        )

        records = pipeline.run_once()

        record = records[0]
        self.assertEqual(record.outcome, Outcome.DRY_RUN)
        self.assertIsNotNone(record.recommendation)
        self.assertEqual(tirion_runner.prompts, [])
        self.assertEqual(
            (self.repo / "app.py").read_text(encoding="utf-8"),
            self.original_source,
        )


class TestRemediationPipelineBranches(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_directory.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        write_file(
            self.repo / "app.py",
            "def f():\n    unused = 100\n    return 0\n",
        )
        self.config = PipelineConfig(
            target_repo=self.repo,
            backup_root=self.base / "backups",
            db_path=self.base / "nightcrew.db",
            test_command=("pytest", "-q"),
            scanner_command=("pysonar",),
            retry_base_delay=0.0,
            retry_jitter=0.0,
        )
        self.store = SQLiteExecutionStore(self.config.db_path)
        self.sonarqube = make_sonar_client([make_raw_issue()])
        self.context_retriever = Mock()
        self.context_retriever.retrieve.return_value = make_context()
        self.omega_analyzer = Mock()
        self.omega_analyzer.analyze.return_value = make_recommendation()
        self.remediator = Mock()
        self.remediator.execute.return_value = FakeAttempt()
        self.remediator.rollback.return_value = RollbackResult(
            restored=True,
            reason="restored",
        )
        self.validator = Mock()
        self.validator.validate.return_value = ValidationOutcome(
            passed=True,
            test_suite=TestSuiteResult(
                results=[
                    TestResult(
                        command=["pytest", "-q"],
                        exit_code=0,
                        passed=True,
                        output="1 passed",
                    )
                ],
                passed=True,
            ),
            sonar_verification=SonarVerificationResult(
                passed=True,
                issue_resolved=True,
                issue_status="RESOLVED",
            ),
            reasons=[],
        )
        self.pipeline = RemediationPipeline(
            self.config,
            sonarqube_client=self.sonarqube,
            omega_analyzer=self.omega_analyzer,
            remediator=self.remediator,
            validator=self.validator,
            store=self.store,
            context_retriever=self.context_retriever,
        )

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_no_issues_completes_run(self):
        self.sonarqube.get_unresolved_issues.return_value = (
            SonarQubeResult(
                success=True,
                data={
                    "issues": [],
                    "total": 0,
                    "pages_fetched": 1,
                },
            )
        )

        records = self.pipeline.run_once()

        self.assertEqual(records, [])
        runs = self.store.get_runs()
        self.assertEqual(runs[-1]["status"], "completed")

    def test_issue_fetch_failure_marks_run_failed(self):
        self.sonarqube.get_unresolved_issues.return_value = (
            SonarQubeResult(
                success=False,
                data=None,
                error="API down",
            )
        )

        with self.assertRaises(PipelineError) as caught:
            self.pipeline.run_once()

        self.assertIn("API down", str(caught.exception))
        self.assertEqual(
            self.store.get_runs()[-1]["status"],
            "failed",
        )

    def test_issue_key_not_found_marks_run_failed(self):
        self.sonarqube.get_unresolved_issues.return_value = (
            SonarQubeResult(
                success=True,
                data={
                    "issues": [make_raw_issue(key="issue-2")],
                    "total": 1,
                    "pages_fetched": 1,
                },
            )
        )

        with self.assertRaises(PipelineError):
            self.pipeline.run_once(issue_key="issue-1")

        self.assertEqual(
            self.store.get_runs()[-1]["status"],
            "failed",
        )

    def test_malformed_issue_marks_run_failed(self):
        self.sonarqube.get_unresolved_issues.return_value = (
            SonarQubeResult(
                success=True,
                data={
                    "issues": [{"component": "project:app.py"}],
                    "total": 1,
                    "pages_fetched": 1,
                },
            )
        )

        with self.assertRaises(PipelineError):
            self.pipeline.run_once()

        self.assertEqual(
            self.store.get_runs()[-1]["status"],
            "failed",
        )

    def test_dry_run_skips_tirion_and_validator(self):
        self.config.dry_run = True

        records = self.pipeline.run_once()

        self.assertEqual(records[0].outcome, Outcome.DRY_RUN)
        self.remediator.execute.assert_not_called()
        self.validator.validate.assert_not_called()
        self.assertIsNotNone(records[0].recommendation)

    def test_change_control_rejection_is_recorded(self):
        self.remediator.execute.return_value = FakeAttempt(
            change_control_ok=False,
            change_control_reason="Unrelated files were modified",
            restored=True,
        )

        records = self.pipeline.run_once()

        record = records[0]
        self.assertEqual(record.outcome, Outcome.REJECTED)
        self.assertIn("Unrelated files", record.error)
        self.assertTrue(record.restored)
        self.validator.validate.assert_not_called()

    def test_validation_failure_rolls_back(self):
        self.validator.validate.return_value = ValidationOutcome(
            passed=False,
            test_suite=TestSuiteResult(
                results=[],
                passed=False,
                error="Tests failed.",
            ),
            sonar_verification=None,
            reasons=["Tests failed."],
        )

        records = self.pipeline.run_once()

        record = records[0]
        self.assertEqual(record.outcome, Outcome.REJECTED)
        self.assertTrue(record.restored)
        self.assertIn("Tests failed", record.error)
        self.remediator.rollback.assert_called_once_with(
            self.remediator.execute.return_value
        )

    def test_validation_exception_rolls_back_and_marks_failed(self):
        self.validator.validate.side_effect = RuntimeError("boom")

        records = self.pipeline.run_once()

        record = records[0]
        self.assertEqual(record.outcome, Outcome.FAILED)
        self.assertTrue(record.restored)
        self.assertIn("boom", record.error)
        self.remediator.rollback.assert_called_once()
        self.assertEqual(
            self.store.get_runs()[-1]["status"],
            "completed_with_failures",
        )

    def test_max_issues_selects_highest_priority(self):
        self.config.dry_run = True
        self.sonarqube.get_unresolved_issues.return_value = (
            SonarQubeResult(
                success=True,
                data={
                    "issues": [
                        make_raw_issue(
                            key="issue-minor",
                            severity="MINOR",
                        ),
                        make_raw_issue(
                            key="issue-blocker",
                            severity="BLOCKER",
                        ),
                    ],
                    "total": 2,
                    "pages_fetched": 1,
                },
            )
        )
        self.omega_analyzer.analyze.side_effect = (
            lambda issue, context: make_recommendation(issue.key)
        )

        records = self.pipeline.run_once(max_issues=1)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].issue_key, "issue-blocker")
        self.omega_analyzer.analyze.assert_called_once()
        analyzed_issue = self.omega_analyzer.analyze.call_args.args[0]
        self.assertEqual(analyzed_issue.key, "issue-blocker")

    def test_issue_key_filter_selects_requested_issue(self):
        self.config.dry_run = True
        self.sonarqube.get_unresolved_issues.return_value = (
            SonarQubeResult(
                success=True,
                data={
                    "issues": [
                        make_raw_issue(key="issue-1"),
                        make_raw_issue(key="issue-2"),
                    ],
                    "total": 2,
                    "pages_fetched": 1,
                },
            )
        )

        records = self.pipeline.run_once(issue_key="issue-2")

        self.assertEqual(records[0].issue_key, "issue-2")

    def test_baseline_quality_gate_is_passed_to_validator(self):
        self.sonarqube.get_quality_gate.return_value = SonarQubeResult(
            success=True,
            data={"status": "OK"},
        )

        self.pipeline.run_once()

        call = self.validator.validate.call_args
        self.assertEqual(call.args[0], "issue-1")
        self.assertEqual(call.args[1], [["pytest", "-q"]])
        self.assertEqual(
            call.kwargs["baseline_quality_gate"],
            "OK",
        )

    def test_invalid_max_issues_is_rejected(self):
        with self.assertRaises(ValueError):
            self.pipeline.run_once(max_issues=0)


class TestPipelineReliability(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_directory.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        write_file(
            self.repo / "app.py",
            "def f():\n    unused = 100\n    return 0\n",
        )
        self.config = PipelineConfig(
            target_repo=self.repo,
            backup_root=self.base / "backups",
            db_path=self.base / "nightcrew.db",
            test_command=("pytest", "-q"),
            scanner_command=("pysonar",),
            retry_base_delay=0.0,
            retry_jitter=0.0,
            max_attempts_per_issue=2,
        )
        self.store = SQLiteExecutionStore(self.config.db_path)
        self.sonarqube = make_sonar_client([make_raw_issue()])
        self.context_retriever = Mock()
        self.context_retriever.retrieve.return_value = make_context()
        self.omega_analyzer = Mock()
        self.omega_analyzer.analyze.return_value = make_recommendation()
        self.remediator = Mock()
        self.remediator.execute.return_value = FakeAttempt()
        self.remediator.rollback.return_value = RollbackResult(
            restored=True,
            reason="restored",
        )
        self.validator = Mock()
        self.validator.validate.return_value = ValidationOutcome(
            passed=True,
            test_suite=TestSuiteResult(
                results=[
                    TestResult(
                        command=["pytest", "-q"],
                        exit_code=0,
                        passed=True,
                        output="1 passed",
                    )
                ],
                passed=True,
            ),
            sonar_verification=SonarVerificationResult(
                passed=True,
                issue_resolved=True,
                issue_status="RESOLVED",
            ),
            reasons=[],
        )
        self.shutdown_controller = ShutdownController()
        self.logger = Mock()
        self.pipeline = self.make_pipeline()

    def tearDown(self):
        self.temp_directory.cleanup()

    def make_pipeline(self, **overrides):
        values = {
            "sonarqube_client": self.sonarqube,
            "omega_analyzer": self.omega_analyzer,
            "remediator": self.remediator,
            "validator": self.validator,
            "store": self.store,
            "context_retriever": self.context_retriever,
            "shutdown_controller": self.shutdown_controller,
            "logger": self.logger,
        }
        values.update(overrides)
        return RemediationPipeline(self.config, **values)

    def fingerprint(self, issue_key: str = "issue-1") -> str:
        return issue_fingerprint(
            self.config.sonarqube_project_key,
            issue_key,
            rule="python:S1481",
            file_path="app.py",
        )

    def seed_attempt(self, outcome: str) -> None:
        self.store.create_run(
            "seed-run",
            project_key=self.config.sonarqube_project_key,
            target_repo=str(self.repo),
        )
        self.store.record_issue_attempt(
            run_id="seed-run",
            issue_key="issue-1",
            fingerprint=self.fingerprint(),
            attempt_number=1,
            outcome=outcome,
            started_at="2026-01-01T00:00:00+00:00",
            finished_at="2026-01-01T00:01:00+00:00",
            error="seed failure",
        )

    def test_transient_sonarqube_failure_is_retried(self):
        self.sonarqube.get_unresolved_issues.side_effect = [
            SonarQubeResult(
                success=False,
                data=None,
                error="temporary outage",
            ),
            SonarQubeResult(
                success=True,
                data={
                    "issues": [make_raw_issue()],
                    "total": 1,
                    "pages_fetched": 1,
                },
            ),
        ]

        records = self.pipeline.run_once()

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].outcome, Outcome.ACCEPTED)
        self.assertEqual(
            self.sonarqube.get_unresolved_issues.call_count,
            2,
        )

    def test_retry_exhaustion_marks_run_failed(self):
        self.sonarqube.get_unresolved_issues.return_value = (
            SonarQubeResult(
                success=False,
                data=None,
                error="persistent API failure",
            )
        )

        with self.assertRaises(PipelineError) as caught:
            self.pipeline.run_once()

        self.assertIn("persistent API failure", str(caught.exception))
        self.assertEqual(
            self.sonarqube.get_unresolved_issues.call_count,
            3,
        )
        self.assertEqual(
            self.store.get_runs()[-1]["status"],
            "failed",
        )
        latest = self.store.get_latest_checkpoint(
            self.store.get_runs()[-1]["id"]
        )
        self.assertEqual(latest["state"], "run_failed")

    def test_duplicate_prevention_skips_accepted_issue(self):
        self.seed_attempt("accepted")

        records = self.pipeline.run_once()

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].outcome, Outcome.SKIPPED)
        self.assertIn(
            "already remediated",
            records[0].metadata["skip_reason"],
        )
        self.omega_analyzer.analyze.assert_not_called()
        self.remediator.execute.assert_not_called()
        self.assertEqual(
            self.store.get_runs()[-1]["status"],
            "completed",
        )

    def test_max_attempts_skips_issue(self):
        self.config.max_attempts_per_issue = 1
        self.pipeline = self.make_pipeline()
        self.seed_attempt("rejected")

        records = self.pipeline.run_once()

        self.assertEqual(records[0].outcome, Outcome.SKIPPED)
        self.assertIn(
            "Maximum remediation attempts",
            records[0].metadata["skip_reason"],
        )
        self.remediator.execute.assert_not_called()

    def test_second_run_skips_previously_accepted_issue(self):
        first = self.pipeline.run_once()
        second = self.pipeline.run_once()

        self.assertEqual(first[0].outcome, Outcome.ACCEPTED)
        self.assertEqual(second[0].outcome, Outcome.SKIPPED)
        self.assertEqual(self.omega_analyzer.analyze.call_count, 1)
        self.assertEqual(self.remediator.execute.call_count, 1)

    def test_shutdown_before_run_marks_run_interrupted(self):
        self.shutdown_controller.request_shutdown("test stop")

        records = self.pipeline.run_once()

        self.assertEqual(records, [])
        self.sonarqube.get_unresolved_issues.assert_not_called()
        run = self.store.get_runs()[-1]
        self.assertEqual(run["status"], "interrupted")
        latest = self.store.get_latest_checkpoint(run["id"])
        self.assertEqual(latest["state"], "run_interrupted")

    def test_shutdown_between_issues_returns_processed_records(self):
        self.config.dry_run = True
        self.pipeline = self.make_pipeline()
        self.sonarqube.get_unresolved_issues.return_value = (
            SonarQubeResult(
                success=True,
                data={
                    "issues": [
                        make_raw_issue(key="issue-1"),
                        make_raw_issue(key="issue-2"),
                    ],
                    "total": 2,
                    "pages_fetched": 1,
                },
            )
        )

        def analyze(issue, context):
            self.shutdown_controller.request_shutdown("stop after first")
            return make_recommendation(issue.key)

        self.omega_analyzer.analyze.side_effect = analyze

        records = self.pipeline.run_once(max_issues=2)

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].issue_key, "issue-1")
        self.assertEqual(self.omega_analyzer.analyze.call_count, 1)
        self.assertEqual(
            self.store.get_runs()[-1]["status"],
            "interrupted",
        )

    def test_expired_deadline_marks_run_timed_out(self):
        calls = iter([0.0, 0.0, 2000.0])

        def clock():
            return next(calls, 2000.0)

        def deadline_factory(duration):
            return ExecutionDeadline(duration, clock=clock)

        pipeline = self.make_pipeline(
            deadline_factory=deadline_factory,
        )

        records = pipeline.run_once()

        self.assertEqual(records, [])
        self.remediator.execute.assert_not_called()
        run = self.store.get_runs()[-1]
        self.assertEqual(run["status"], "timed_out")
        latest = self.store.get_latest_checkpoint(run["id"])
        self.assertEqual(latest["state"], "run_timed_out")

    def test_checkpoints_and_events_are_persisted(self):
        records = self.pipeline.run_once()
        run_id = records[0].run_id

        checkpoint_states = [
            checkpoint["state"]
            for checkpoint in self.store.get_checkpoints(run_id)
        ]
        event_types = [
            event["event_type"]
            for event in self.store.get_events(run_id)
        ]

        self.assertIn("issue_processed", checkpoint_states)
        self.assertIn("run_finished", checkpoint_states)
        self.assertIn("run_started", event_types)
        self.assertIn("issues_retrieved", event_types)
        self.assertIn("issue_started", event_types)
        self.assertIn("issue_processed", event_types)
        self.assertIn("run_finished", event_types)

    def test_interrupted_runs_are_recovered_at_start(self):
        self.store.create_run(
            "stale-run",
            project_key=self.config.sonarqube_project_key,
            target_repo=str(self.repo),
        )

        self.pipeline.run_once()

        stale = self.store.get_run("stale-run")
        self.assertEqual(stale["status"], "interrupted")
        events = self.store.get_events("stale-run")
        self.assertTrue(
            any(
                event["event_type"] == "run_recovered"
                for event in events
            )
        )

    def test_structured_logger_receives_lifecycle_events(self):
        self.pipeline.run_once()

        events = [
            call.kwargs.get("extra", {}).get("event")
            for call in self.logger.log.call_args_list
        ]

        self.assertIn("run_started", events)
        self.assertIn("issue_processed", events)
        self.assertIn("run_finished", events)


if __name__ == "__main__":
    unittest.main()
