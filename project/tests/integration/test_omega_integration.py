import json
import unittest
from unittest.mock import patch, Mock

from project.src.integrations.omega import OmegaRunner


class TestOmegaRunner(unittest.TestCase):

    def setUp(self):
        self.runner = OmegaRunner.__new__(OmegaRunner)
        self.runner.workspace = OmegaRunner.__init__.__globals__["DEFAULT_WORKSPACE"]
        self.runner.timeout = 10
        self.runner.npx = "/usr/bin/npx"

    def test_empty_prompt_rejected(self):
        with self.assertRaises(ValueError):
            self.runner.run("")

    @patch.dict("os.environ", {}, clear=True)
    def test_missing_fireworks_credentials(self):
        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIn("FIREWORKS_API_KEY", result.error)

    @patch("project.src.integrations.omega.subprocess.run")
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

    @patch("project.src.integrations.omega.subprocess.run")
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

    @patch("project.src.integrations.omega.subprocess.run")
    @patch.dict("os.environ", {"FIREWORKS_API_KEY": "test-key"})
    def test_execution_timeout(self, mock_run):
        import subprocess

        mock_run.side_effect = subprocess.TimeoutExpired(
            cmd="npx tsx src/server.ts",
            timeout=10,
        )

        result = self.runner.run("Inspect repository")

        self.assertFalse(result.success)
        self.assertIn("exceeded", result.error)


if __name__ == "__main__":
    unittest.main()
