
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from src.integrations.omega import OmegaRunner
from src.utils.workspace import WORKSPACE_ENV_VAR, get_workspace_root


class TestOmegaRunner(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(
            "os.environ",
            {WORKSPACE_ENV_VAR: str(Path(temp.name).resolve())},
        )
        env.start()
        self.addCleanup(env.stop)
        self.runner = OmegaRunner.__new__(OmegaRunner)
        self.runner.workspace = get_workspace_root()
        self.runner.timeout = 10
        self.runner.npx = "/usr/bin/npx"

    # --------------------------------------------------
    # Constructor validation tests
    # --------------------------------------------------

    @patch(
        "src.integrations.omega.shutil.which",
        return_value=None,
    )
    def test_missing_npx(self, mock_which):
        with self.assertRaisesRegex(FileNotFoundError, "npx"):
            OmegaRunner()

    @patch(
        "src.integrations.omega.shutil.which",
        return_value="/usr/bin/npx",
    )
    def test_missing_workspace(self, mock_which):
        with self.assertRaises(NotADirectoryError):
            OmegaRunner(
                workspace="/tmp/nonexistent-nightcrew-workspace"
            )

    @patch(
        "src.integrations.omega.shutil.which",
        return_value="/usr/bin/npx",
    )
    @patch(
        "src.integrations.omega.Path.is_file",
        return_value=False,
    )
    def test_missing_server_file(self, mock_is_file, mock_which):
        with self.assertRaisesRegex(FileNotFoundError, "server.ts"):
            OmegaRunner()

    @patch(
        "src.integrations.omega.shutil.which",
        return_value="/usr/bin/npx",
    )
    @patch("src.integrations.omega.OMEGA_ROOT")
    def test_missing_node_modules(self, mock_omega_root, mock_which):
        mock_omega_root.__truediv__.return_value.is_file.return_value = True
        mock_omega_root.__truediv__.return_value.is_dir.return_value = False

        with self.assertRaisesRegex(FileNotFoundError, "dependencies"):
            OmegaRunner()

    @patch(
        "src.integrations.omega.shutil.which",
        return_value="/usr/bin/npx",
    )
    def test_rejects_unapproved_workspace(self, mock_which):
        with patch(
            "src.integrations.omega.Path.is_dir",
            return_value=True,
        ):
            with self.assertRaisesRegex(
                ValueError,
                "approved workspace",
            ):
                OmegaRunner(workspace="/tmp/unapproved-workspace")

    # --------------------------------------------------
    # Omega execution tests
    # --------------------------------------------------

    def test_empty_prompt_rejected(self):
        with self.assertRaises(ValueError):
            self.runner.run("")

    @patch.dict("os.environ", {}, clear=True)
    def test_missing_fireworks_credentials(self):
        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIn("FIREWORKS_API_KEY", result.error)

    @patch("src.integrations.omega.subprocess.run")
    @patch.dict("os.environ", {"FIREWORKS_API_KEY": "test-key"})
    def test_successful_response(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout=json.dumps({
                "success": True,
                "content": "Repository inspected successfully.",
                "toolResults": [
                    {"name": "terminal_list", "ok": True},
                    {"name": "terminal_read", "ok": True},
                ],
            }),
            stderr="",
        )

        result = self.runner.run("Inspect repository")

        self.assertTrue(result.success)
        self.assertEqual(
            result.content,
            "Repository inspected successfully.",
        )
        self.assertEqual(len(result.tool_results), 2)

    @patch("src.integrations.omega.subprocess.run")
    @patch.dict("os.environ", {"FIREWORKS_API_KEY": "test-key"})
    def test_invalid_json_response(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout="This is not JSON",
            stderr="",
        )

        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIn("Invalid JSON", result.error)

    @patch("src.integrations.omega.subprocess.run")
    @patch.dict("os.environ", {"FIREWORKS_API_KEY": "test-key"})
    def test_execution_timeout(self, mock_run):
        mock_run.side_effect = subprocess.TimeoutExpired(
            cmd="npx tsx src/server.ts",
            timeout=10,
        )

        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIn("exceeded", result.error)


if __name__ == "__main__":
    unittest.main()
