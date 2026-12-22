
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.integrations.tirion import (
    TirionRunner,
    is_wsl_environment,
    get_windows_local_app_data,
    windows_to_wsl_path,
    wsl_to_windows_path,
)


class TestTirionHelpers(unittest.TestCase):

    @patch("src.integrations.tirion.platform.uname")
    def test_detect_wsl_environment(self, mock_uname):
        mock_uname.return_value = Mock(release="5.15.90-microsoft-standard")
        self.assertTrue(is_wsl_environment())

    @patch("src.integrations.tirion.platform.uname")
    def test_detect_non_wsl_environment(self, mock_uname):
        mock_uname.return_value = Mock(release="6.8.0-generic")
        self.assertFalse(is_wsl_environment())

    @patch("src.integrations.tirion.platform.uname")
    def test_wsl_detection_os_error(self, mock_uname):
        mock_uname.side_effect = OSError("Platform unavailable")
        self.assertFalse(is_wsl_environment())

    @patch("src.integrations.tirion.subprocess.run")
    def test_get_windows_local_app_data(self, mock_run):
        mock_run.return_value = Mock(
            stdout=r"C:\Users\Test\AppData\Local" + "\n"
        )

        result = get_windows_local_app_data()

        self.assertEqual(result, r"C:\Users\Test\AppData\Local")

    @patch("src.integrations.tirion.subprocess.run")
    def test_empty_windows_local_app_data(self, mock_run):
        mock_run.return_value = Mock(stdout="  \n")

        with self.assertRaisesRegex(
            RuntimeError,
            "Could not determine",
        ):
            get_windows_local_app_data()

    @patch("src.integrations.tirion.subprocess.run")
    def test_windows_to_wsl_path(self, mock_run):
        mock_run.return_value = Mock(
            stdout="/mnt/c/Users/Test/tirion.exe\n"
        )

        result = windows_to_wsl_path(r"C:\Users\Test\tirion.exe")

        self.assertEqual(
            result,
            Path("/mnt/c/Users/Test/tirion.exe"),
        )

    @patch("src.integrations.tirion.subprocess.run")
    def test_empty_windows_to_wsl_path(self, mock_run):
        mock_run.return_value = Mock(stdout=" \n")

        with self.assertRaisesRegex(RuntimeError, "Could not convert"):
            windows_to_wsl_path(r"C:\invalid\path")

    @patch("src.integrations.tirion.subprocess.run")
    def test_wsl_to_windows_path(self, mock_run):
        mock_run.return_value = Mock(
            stdout=r"D:\NightShiftHackathon\repositories" + "\n"
        )

        result = wsl_to_windows_path(
            Path("/mnt/d/NightShiftHackathon/repositories")
        )

        self.assertEqual(
            result,
            r"D:\NightShiftHackathon\repositories",
        )

    @patch("src.integrations.tirion.subprocess.run")
    def test_empty_wsl_to_windows_path(self, mock_run):
        mock_run.return_value = Mock(stdout=" \n")

        with self.assertRaisesRegex(RuntimeError, "Could not convert"):
            wsl_to_windows_path(Path("/invalid/path"))


class TestTirionRunnerInitialization(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_directory.name)

    def tearDown(self):
        self.temp_directory.cleanup()

    @patch("src.integrations.tirion.is_wsl_environment", return_value=False)
    @patch("src.integrations.tirion.shutil.which", return_value="/usr/bin/tirion")
    @patch("src.integrations.tirion.Path.is_file", return_value=True)
    def test_initialization_with_path_in_path(
        self, mock_is_file, mock_which, mock_wsl
    ):
        runner = TirionRunner(workspace=self.workspace)

        self.assertEqual(runner.executable, Path("/usr/bin/tirion"))
        self.assertFalse(runner.is_wsl)

    @patch("src.integrations.tirion.is_wsl_environment", return_value=False)
    @patch("src.integrations.tirion.shutil.which", return_value=None)
    @patch.dict("os.environ", {}, clear=True)
    def test_missing_local_app_data(
        self, mock_which, mock_wsl
    ):
        with self.assertRaisesRegex(RuntimeError, "LOCALAPPDATA"):
            TirionRunner(workspace=self.workspace)

    @patch("src.integrations.tirion.is_wsl_environment", return_value=False)
    @patch("src.integrations.tirion.shutil.which", return_value=None)
    @patch.dict(
        "os.environ",
        {"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"},
    )
    @patch("src.integrations.tirion.Path.is_file", return_value=True)
    def test_windows_local_app_data_fallback(
        self, mock_is_file, mock_which, mock_wsl
    ):
        runner = TirionRunner(workspace=self.workspace)

        self.assertIn("tirion.exe", str(runner.executable))

    @patch("src.integrations.tirion.is_wsl_environment", return_value=True)
    @patch("src.integrations.tirion.shutil.which", return_value=None)
    @patch(
        "src.integrations.tirion.get_windows_local_app_data",
        return_value=r"C:\Users\Test\AppData\Local",
    )
    @patch(
        "src.integrations.tirion.windows_to_wsl_path",
        return_value=Path("/mnt/c/Users/Test/tirion.exe"),
    )
    @patch("src.integrations.tirion.Path.is_file", return_value=True)
    def test_wsl_initialization(
        self,
        mock_is_file,
        mock_convert,
        mock_local_app_data,
        mock_which,
        mock_wsl,
    ):
        runner = TirionRunner(workspace=self.workspace)

        self.assertTrue(runner.is_wsl)
        self.assertEqual(
            runner.executable,
            Path("/mnt/c/Users/Test/tirion.exe"),
        )

    @patch("src.integrations.tirion.is_wsl_environment", return_value=False)
    @patch("src.integrations.tirion.shutil.which", return_value=None)
    @patch.dict(
        "os.environ",
        {"LOCALAPPDATA": r"C:\Users\Test\AppData\Local"},
    )
    @patch("src.integrations.tirion.Path.is_file", return_value=False)
    def test_missing_tirion_executable(
        self, mock_is_file, mock_which, mock_wsl
    ):
        with self.assertRaisesRegex(
            FileNotFoundError,
            "Tirion executable not found",
        ):
            TirionRunner(workspace=self.workspace)

    @patch("src.integrations.tirion.is_wsl_environment", return_value=False)
    def test_missing_workspace(self, mock_wsl):
        with self.assertRaises(NotADirectoryError):
            TirionRunner(
                workspace=self.workspace / "missing-directory"
            )


class TestTirionRunnerExecution(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp_directory.name)

        self.runner = TirionRunner.__new__(TirionRunner)
        self.runner.workspace = self.workspace
        self.runner.model = "test-model"
        self.runner.timeout = 10
        self.runner.is_wsl = False
        self.runner.executable = Path("/usr/bin/tirion")

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_empty_prompt_rejected(self):
        with self.assertRaises(ValueError):
            self.runner.run("")

        with self.assertRaises(ValueError):
            self.runner.run("   ")

    @patch("src.integrations.tirion.subprocess.run")
    def test_successful_execution(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout=json.dumps({
                "outcome": {"status": "completed"},
                "final_text": "Repository inspected successfully.",
                "session_id": "test-session",
                "provider": "fireworks",
                "effective_model": "test-model",
            }),
            stderr="",
        )

        result = self.runner.run("Inspect repository")

        self.assertTrue(result.success)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(
            result.final_text,
            "Repository inspected successfully.",
        )
        self.assertEqual(result.session_id, "test-session")
        self.assertEqual(result.provider, "fireworks")
        self.assertEqual(result.model, "test-model")

    @patch("src.integrations.tirion.subprocess.run")
    def test_wsl_execution_converts_workspace_path(self, mock_run):
        self.runner.is_wsl = True

        with patch(
            "src.integrations.tirion.wsl_to_windows_path",
            return_value=r"D:\NightShiftHackathon\repositories",
        ) as mock_convert:
            mock_run.return_value = Mock(
                returncode=0,
                stdout=json.dumps({
                    "outcome": {"status": "completed"},
                    "final_text": "WSL execution successful.",
                }),
                stderr="",
            )

            result = self.runner.run("Inspect repository")

        mock_convert.assert_called_once_with(self.workspace)
        self.assertTrue(result.success)

    @patch("src.integrations.tirion.subprocess.run")
    def test_execution_timeout(self, mock_run):
        mock_run.side_effect = subprocess.TimeoutExpired(
            cmd="tirion",
            timeout=40,
        )

        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIsNone(result.exit_code)
        self.assertIn("exceeded", result.error)

    @patch("src.integrations.tirion.subprocess.run")
    def test_execution_os_error(self, mock_run):
        mock_run.side_effect = OSError("Executable unavailable")

        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIsNone(result.exit_code)
        self.assertIn("Could not launch Tirion", result.error)

    @patch("src.integrations.tirion.subprocess.run")
    def test_invalid_json_response(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout="Not valid JSON",
            stderr="Tirion diagnostic output",
        )

        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIn("Invalid JSON", result.error)
        self.assertEqual(result.stderr, "Tirion diagnostic output")

    @patch("src.integrations.tirion.subprocess.run")
    def test_incomplete_outcome(self, mock_run):
        mock_run.return_value = Mock(
            returncode=1,
            stdout=json.dumps({
                "outcome": {"status": "failed"},
                "final_text": "Execution failed.",
            }),
            stderr="Execution diagnostic",
        )

        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("did not complete successfully", result.error)

    @patch("src.integrations.tirion.subprocess.run")
    def test_missing_outcome_defaults_to_empty(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout=json.dumps({
                "final_text": "No outcome provided."
            }),
            stderr="",
        )

        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIn("Outcome: None", result.error)


if __name__ == "__main__":
    unittest.main()
