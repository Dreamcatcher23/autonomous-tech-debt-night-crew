import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.integrations.sonar_scanner import SonarScanner, read_report_task


class TestSonarScanner(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_directory.name)

    def tearDown(self):
        self.temp_directory.cleanup()

    def make_scanner(self, **overrides):
        values = {
            "workspace": self.workspace,
            "project_key": "test-project",
            "host_url": "http://localhost:9000",
            "token": "test-token",
            "command": ["pysonar"],
            "timeout": 30,
        }
        values.update(overrides)
        return SonarScanner(**values)

    def write_report_task(self, content: str) -> None:
        scanner_dir = self.workspace / ".scannerwork"
        scanner_dir.mkdir(exist_ok=True)
        (scanner_dir / "report-task.txt").write_text(
            content,
            encoding="utf-8",
        )

    @patch("src.integrations.sonar_scanner.subprocess.run")
    def test_successful_scan_reads_task_metadata(self, mock_run):
        self.write_report_task(
            "projectKey=test-project\n"
            "ceTaskId=task-123\n"
            "dashboardUrl=http://localhost:9000/dashboard\n"
        )
        mock_run.return_value = Mock(
            returncode=0,
            stdout="scanner complete",
            stderr="",
        )

        scanner = self.make_scanner()
        result = scanner.run()

        self.assertTrue(result.success)
        self.assertEqual(result.task_id, "task-123")
        self.assertEqual(
            result.dashboard_url,
            "http://localhost:9000/dashboard",
        )

        command = mock_run.call_args.args[0]
        self.assertIn("-Dsonar.projectKey=test-project", command)
        self.assertIn("-Dsonar.host.url=http://localhost:9000", command)
        self.assertIn("-Dsonar.sources=.", command)
        self.assertNotIn("test-token", command)

        env = mock_run.call_args.kwargs["env"]
        self.assertEqual(env["SONAR_TOKEN"], "test-token")
        self.assertEqual(
            mock_run.call_args.kwargs["cwd"],
            self.workspace.resolve(),
        )

    @patch("src.integrations.sonar_scanner.subprocess.run")
    def test_scanner_failure_redacts_token(self, mock_run):
        mock_run.return_value = Mock(
            returncode=1,
            stdout="",
            stderr=(
                "failure using test-token and "
                "Authorization: Bearer test-token"
            ),
        )

        result = self.make_scanner().run()

        self.assertFalse(result.success)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("exit code 1", result.error)
        self.assertNotIn("test-token", result.stderr)
        self.assertIn("REDACTED", result.stderr)

    @patch("src.integrations.sonar_scanner.subprocess.run")
    def test_scanner_timeout(self, mock_run):
        mock_run.side_effect = subprocess.TimeoutExpired(
            cmd="pysonar",
            timeout=30,
        )

        result = self.make_scanner().run()

        self.assertFalse(result.success)
        self.assertIn("exceeded", result.error)

    @patch("src.integrations.sonar_scanner.subprocess.run")
    def test_scanner_launch_error(self, mock_run):
        mock_run.side_effect = OSError("executable not found")

        result = self.make_scanner().run()

        self.assertFalse(result.success)
        self.assertIn("Could not launch", result.error)

    @patch("src.integrations.sonar_scanner.subprocess.run")
    def test_missing_report_task_still_returns_success(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout="done",
            stderr="",
        )

        result = self.make_scanner().run()

        self.assertTrue(result.success)
        self.assertIsNone(result.task_id)
        self.assertIsNone(result.dashboard_url)

    def test_constructor_validation(self):
        with self.assertRaises(NotADirectoryError):
            self.make_scanner(workspace=self.workspace / "missing")

        with self.assertRaises(ValueError):
            self.make_scanner(project_key=" ")

        with self.assertRaises(ValueError):
            self.make_scanner(host_url="invalid-host")

        with self.assertRaises(ValueError):
            self.make_scanner(timeout=0)

        with self.assertRaises(ValueError):
            self.make_scanner(command=["pysonar", " "])

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_token_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "SONAR_TOKEN"):
            SonarScanner(
                workspace=self.workspace,
                project_key="test-project",
                host_url="http://localhost:9000",
                command=["pysonar"],
            )

    def test_read_report_task_ignores_comments_and_blank_lines(self):
        self.write_report_task(
            "# comment\n\nprojectKey=test-project\n"
            "ceTaskId=task-1\n"
        )

        data = read_report_task(self.workspace)

        self.assertEqual(data["projectKey"], "test-project")
        self.assertEqual(data["ceTaskId"], "task-1")

    @patch("src.integrations.sonar_scanner.shutil.which")
    def test_default_command_uses_available_scanner(self, mock_which):
        mock_which.side_effect = (
            lambda name: "/usr/bin/pysonar" if name == "pysonar" else None
        )

        scanner = self.make_scanner(command=None)

        self.assertEqual(scanner.command, ["/usr/bin/pysonar"])

    @patch("src.integrations.sonar_scanner.shutil.which", return_value=None)
    def test_default_command_missing(self, mock_which):
        with self.assertRaises(FileNotFoundError):
            self.make_scanner(command=None)


if __name__ == "__main__":
    unittest.main()
