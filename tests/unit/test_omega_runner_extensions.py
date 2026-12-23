import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.integrations.omega import OmegaRunner
from src.utils.workspace import WORKSPACE_ENV_VAR


class TestOmegaRunnerWorkspaceScoping(unittest.TestCase):

    @patch("src.integrations.omega.subprocess.run")
    @patch.dict("os.environ", {"FIREWORKS_API_KEY": "test-key"})
    def test_run_includes_request_workspace(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout=json.dumps(
                {
                    "success": True,
                    "content": "ok",
                    "toolResults": [],
                }
            ),
            stderr="",
        )
        runner = OmegaRunner.__new__(OmegaRunner)
        runner.workspace = Path(tempfile.gettempdir()).resolve()
        runner.timeout = 10
        runner.npx = "/usr/bin/npx"
        runner.request_workspace = "test-repo"

        result = runner.run("Inspect repository")

        self.assertTrue(result.success)
        payload = json.loads(mock_run.call_args.kwargs["input"])
        self.assertEqual(payload["workspace"], "test-repo")
        self.assertEqual(payload["input"], "Inspect repository")
        # The Node runtime must enforce the same approved root.
        self.assertEqual(
            mock_run.call_args.kwargs["env"][WORKSPACE_ENV_VAR],
            str(runner.workspace),
        )

    @patch("src.integrations.omega.subprocess.run")
    @patch.dict("os.environ", {"FIREWORKS_API_KEY": "test-key"})
    def test_run_without_request_workspace_omits_field(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout=json.dumps(
                {
                    "success": True,
                    "content": "ok",
                    "toolResults": [],
                }
            ),
            stderr="",
        )
        runner = OmegaRunner.__new__(OmegaRunner)
        runner.workspace = Path(tempfile.gettempdir()).resolve()
        runner.timeout = 10
        runner.npx = "/usr/bin/npx"

        result = runner.run("Inspect repository")

        self.assertTrue(result.success)
        payload = json.loads(mock_run.call_args.kwargs["input"])
        self.assertNotIn("workspace", payload)

    @patch("src.integrations.omega.shutil.which", return_value="/usr/bin/npx")
    @patch("src.integrations.omega.OMEGA_ROOT")
    def test_request_workspace_validation(
        self,
        mock_omega_root,
        mock_which,
    ):
        mock_omega_root.__truediv__.return_value.is_file.return_value = True
        mock_omega_root.__truediv__.return_value.is_dir.return_value = True

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            approved = base / "repositories"
            approved.mkdir()
            repo = approved / "target-repo"
            repo.mkdir()
            outside = base / "outside"
            outside.mkdir()

            with patch.dict(
                "os.environ",
                {WORKSPACE_ENV_VAR: str(approved)},
            ):
                runner = OmegaRunner(
                    workspace=approved,
                    request_workspace=repo,
                )
                self.assertEqual(
                    runner.request_workspace,
                    "target-repo",
                )

                with self.assertRaises(ValueError):
                    OmegaRunner(
                        workspace=approved,
                        request_workspace=outside,
                    )

                with self.assertRaises(NotADirectoryError):
                    OmegaRunner(
                        workspace=approved,
                        request_workspace=approved / "missing",
                    )


if __name__ == "__main__":
    unittest.main()
