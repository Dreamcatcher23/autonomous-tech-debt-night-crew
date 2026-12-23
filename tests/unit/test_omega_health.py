import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.reliability.health import OmegaHealthCheck
from src.utils.workspace import WORKSPACE_ENV_VAR


class TestOmegaHealthCheck(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.omega = self.root / "omega"
        (self.omega / "src").mkdir(parents=True)
        (self.omega / "src" / "server.ts").write_text("// server")
        (self.omega / "node_modules").mkdir()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()

    def check(self, **kwargs):
        with patch.dict(
            "os.environ",
            {
                WORKSPACE_ENV_VAR: str(self.workspace),
                "FIREWORKS_API_KEY": "placeholder",
            },
            clear=True,
        ), patch(
            "src.reliability.health.shutil.which",
            return_value="/usr/bin/npx",
        ):
            return OmegaHealthCheck(self.omega, **kwargs).check()

    def test_reports_missing_local_configuration(self):
        status = self.check()

        self.assertFalse(status.healthy)
        self.assertIn("omega.example.json", status.details)

    def test_healthy_when_configuration_and_workspace_exist(self):
        (self.omega / "config").mkdir()
        (self.omega / "config" / "omega.json").write_text("{}")

        status = self.check()

        self.assertTrue(status.healthy, status.details)

    def test_reports_missing_workspace_directory(self):
        (self.omega / "config").mkdir()
        (self.omega / "config" / "omega.json").write_text("{}")
        self.workspace.rmdir()

        status = self.check()

        self.assertFalse(status.healthy)
        self.assertIn("workspace", status.details.lower())


if __name__ == "__main__":
    unittest.main()
