import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from src.orchestrator.cli import build_parser, main
from src.orchestrator.config import PipelineConfig
from src.orchestrator.models import ExecutionRecord, Outcome
from src.reliability.health import HealthStatus


class TestCli(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_directory.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.config = PipelineConfig(
            target_repo=self.repo,
            backup_root=self.base / "backups",
            db_path=self.base / "nightcrew.db",
        )

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_parser_defaults(self):
        args = build_parser().parse_args([])

        self.assertIsNone(args.issue_key)
        self.assertFalse(args.dry_run)
        self.assertFalse(args.health_check)
        self.assertFalse(args.autonomous)
        self.assertFalse(args.short_mode)
        self.assertIsNone(args.duration_seconds)
        self.assertIsNone(args.poll_seconds)
        self.assertIsNone(args.progress_seconds)
        self.assertIsNone(args.max_cycles)
        self.assertEqual(args.max_issues, 1)

    def test_parser_parses_options(self):
        args = build_parser().parse_args(
            [
                "--issue-key",
                "issue-1",
                "--max-issues",
                "3",
                "--dry-run",
                "--health-check",
            ]
        )

        self.assertEqual(args.issue_key, "issue-1")
        self.assertEqual(args.max_issues, 3)
        self.assertTrue(args.dry_run)
        self.assertTrue(args.health_check)

    @patch("src.orchestrator.cli.PipelineConfig.from_env")
    @patch("src.orchestrator.cli.RemediationPipeline")
    def test_main_success_prints_records(
        self,
        mock_pipeline_class,
        mock_from_env,
    ):
        mock_from_env.return_value = self.config
        pipeline = mock_pipeline_class.return_value
        pipeline.run_once.return_value = [
            ExecutionRecord(
                run_id="run-1",
                issue_key="issue-1",
                outcome=Outcome.ACCEPTED,
                started_at="2026-01-01T00:00:00+00:00",
                finished_at="2026-01-01T00:01:00+00:00",
            )
        ]

        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main([])

        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertEqual(
            payload["run_records"][0]["outcome"],
            "accepted",
        )
        pipeline.run_once.assert_called_once_with(
            issue_key=None,
            max_issues=1,
        )

    @patch("src.orchestrator.cli.PipelineConfig.from_env")
    @patch("src.orchestrator.cli.RemediationPipeline")
    def test_main_error_redacts_secret(
        self,
        mock_pipeline_class,
        mock_from_env,
    ):
        mock_from_env.return_value = self.config
        mock_pipeline_class.side_effect = RuntimeError(
            "Authorization: Bearer super-secret-token"
        )

        stderr = io.StringIO()

        with redirect_stderr(stderr):
            code = main([])

        self.assertEqual(code, 1)
        self.assertNotIn("super-secret-token", stderr.getvalue())
        self.assertIn("REDACTED", stderr.getvalue())
        payload = json.loads(stderr.getvalue())
        self.assertIn("error", payload)

    @patch("src.orchestrator.cli.PipelineConfig.from_env")
    @patch("src.orchestrator.cli.RemediationPipeline")
    def test_main_applies_overrides(
        self,
        mock_pipeline_class,
        mock_from_env,
    ):
        mock_from_env.return_value = self.config
        mock_pipeline_class.return_value.run_once.return_value = []

        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(
                [
                    "--dry-run",
                    "--max-issues",
                    "2",
                    "--project-key",
                    "custom-project",
                ]
            )

        self.assertEqual(code, 0)
        self.assertTrue(self.config.dry_run)
        self.assertEqual(
            self.config.sonarqube_project_key,
            "custom-project",
        )
        mock_pipeline_class.return_value.run_once.assert_called_once_with(
            issue_key=None,
            max_issues=2,
        )

    def test_invalid_max_issues_returns_error(self):
        stderr = io.StringIO()

        with redirect_stderr(stderr):
            code = main(["--max-issues", "0"])

        self.assertEqual(code, 1)
        self.assertIn("greater than zero", stderr.getvalue())

    @patch(
        "src.orchestrator.cli.build_default_health_checks",
        return_value=[],
    )
    @patch("src.orchestrator.cli.HealthChecker")
    def test_health_check_success(
        self,
        mock_checker_class,
        mock_build_checks,
    ):
        mock_checker_class.return_value.run_all.return_value = [
            HealthStatus(
                name="tirion",
                healthy=True,
                details="ok",
            )
        ]
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(["--health-check"])

        self.assertEqual(code, 0)
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["healthy"])
        self.assertEqual(payload["checks"][0]["name"], "tirion")
        mock_build_checks.assert_called_once()

    @patch(
        "src.orchestrator.cli.build_default_health_checks",
        return_value=[],
    )
    @patch("src.orchestrator.cli.HealthChecker")
    def test_health_check_failure_returns_nonzero(
        self,
        mock_checker_class,
        mock_build_checks,
    ):
        mock_checker_class.return_value.run_all.return_value = [
            HealthStatus(
                name="docker",
                healthy=False,
                details="daemon unavailable",
            )
        ]
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(["--health-check"])

        self.assertEqual(code, 1)
        payload = json.loads(stdout.getvalue())
        self.assertFalse(payload["healthy"])
        self.assertEqual(payload["checks"][0]["name"], "docker")

    @patch("src.orchestrator.cli.AutonomousRunner")
    @patch("src.orchestrator.cli.RemediationPipeline")
    @patch("src.orchestrator.cli.PipelineConfig.from_env")
    @patch("src.orchestrator.cli.configure_logging")
    def test_short_mode_uses_safe_defaults(
        self,
        mock_configure_logging,
        mock_from_env,
        mock_pipeline_class,
        mock_runner_class,
    ):
        mock_from_env.return_value = self.config
        pipeline = mock_pipeline_class.return_value
        pipeline.store = Mock()
        result = Mock()
        result.status = "completed"
        result.to_dict.return_value = {
            "status": "completed",
            "mode": "short",
            "cycles": 1,
        }
        mock_runner_class.return_value.run.return_value = result
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(["--short-mode"])

        self.assertEqual(code, 0)
        kwargs = mock_runner_class.call_args.kwargs
        self.assertEqual(kwargs["duration_seconds"], 60.0)
        self.assertEqual(kwargs["poll_interval_seconds"], 5.0)
        self.assertEqual(kwargs["progress_interval_seconds"], 10.0)
        self.assertEqual(kwargs["max_cycles"], 1)
        self.assertEqual(kwargs["max_issues_per_cycle"], 1)
        self.assertTrue(kwargs["short_mode"])
        self.assertTrue(callable(kwargs["sleep_fn"]))
        payload = json.loads(stdout.getvalue())
        self.assertEqual(payload["autonomous_run"]["status"], "completed")

    @patch("src.orchestrator.cli.AutonomousRunner")
    @patch("src.orchestrator.cli.RemediationPipeline")
    @patch("src.orchestrator.cli.PipelineConfig.from_env")
    @patch("src.orchestrator.cli.configure_logging")
    def test_autonomous_defaults_to_six_hours(
        self,
        mock_configure_logging,
        mock_from_env,
        mock_pipeline_class,
        mock_runner_class,
    ):
        mock_from_env.return_value = self.config
        mock_pipeline_class.return_value.store = Mock()
        result = Mock()
        result.status = "completed"
        result.to_dict.return_value = {"status": "completed"}
        mock_runner_class.return_value.run.return_value = result
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(["--autonomous"])

        self.assertEqual(code, 0)
        kwargs = mock_runner_class.call_args.kwargs
        self.assertEqual(kwargs["duration_seconds"], 21600.0)
        self.assertEqual(kwargs["poll_interval_seconds"], 300.0)
        self.assertEqual(kwargs["progress_interval_seconds"], 60.0)
        self.assertIsNone(kwargs["max_cycles"])
        self.assertFalse(kwargs["short_mode"])

    @patch("src.orchestrator.cli.AutonomousRunner")
    @patch("src.orchestrator.cli.RemediationPipeline")
    @patch("src.orchestrator.cli.PipelineConfig.from_env")
    @patch("src.orchestrator.cli.configure_logging")
    def test_autonomous_overrides(
        self,
        mock_configure_logging,
        mock_from_env,
        mock_pipeline_class,
        mock_runner_class,
    ):
        mock_from_env.return_value = self.config
        mock_pipeline_class.return_value.store = Mock()
        result = Mock()
        result.status = "completed"
        result.to_dict.return_value = {"status": "completed"}
        mock_runner_class.return_value.run.return_value = result
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(
                [
                    "--autonomous",
                    "--duration-seconds",
                    "120",
                    "--poll-seconds",
                    "5",
                    "--progress-seconds",
                    "10",
                    "--max-cycles",
                    "2",
                    "--max-issues",
                    "3",
                ]
            )

        self.assertEqual(code, 0)
        kwargs = mock_runner_class.call_args.kwargs
        self.assertEqual(kwargs["duration_seconds"], 120.0)
        self.assertEqual(kwargs["poll_interval_seconds"], 5.0)
        self.assertEqual(kwargs["progress_interval_seconds"], 10.0)
        self.assertEqual(kwargs["max_cycles"], 2)
        self.assertEqual(kwargs["max_issues_per_cycle"], 3)

    def test_autonomous_options_require_mode(self):
        stderr = io.StringIO()

        with redirect_stderr(stderr):
            code = main(["--duration-seconds", "60"])

        self.assertEqual(code, 1)
        self.assertIn(
            "require --autonomous or --short-mode",
            stderr.getvalue(),
        )

    @patch("src.orchestrator.cli.AutonomousRunner")
    @patch("src.orchestrator.cli.RemediationPipeline")
    @patch("src.orchestrator.cli.PipelineConfig.from_env")
    @patch("src.orchestrator.cli.configure_logging")
    def test_autonomous_non_completed_status_returns_nonzero(
        self,
        mock_configure_logging,
        mock_from_env,
        mock_pipeline_class,
        mock_runner_class,
    ):
        mock_from_env.return_value = self.config
        mock_pipeline_class.return_value.store = Mock()
        result = Mock()
        result.status = "interrupted"
        result.to_dict.return_value = {"status": "interrupted"}
        mock_runner_class.return_value.run.return_value = result
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main(["--short-mode"])

        self.assertEqual(code, 1)

    @patch("src.orchestrator.cli.PipelineConfig.from_env")
    @patch("src.orchestrator.cli.RemediationPipeline")
    @patch("src.orchestrator.cli.configure_logging")
    def test_main_configures_structured_logging(
        self,
        mock_configure_logging,
        mock_pipeline_class,
        mock_from_env,
    ):
        mock_from_env.return_value = self.config
        mock_pipeline_class.return_value.run_once.return_value = []
        stdout = io.StringIO()

        with redirect_stdout(stdout):
            code = main([])

        self.assertEqual(code, 0)
        mock_configure_logging.assert_called_once_with(
            self.config.log_level
        )


if __name__ == "__main__":
    unittest.main()
