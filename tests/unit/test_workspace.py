import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.utils.workspace import (
    DEFAULT_WORKSPACE_ROOT,
    WORKSPACE_ENV_VAR,
    get_workspace_root,
)


class TestGetWorkspaceRoot(unittest.TestCase):

    @patch.dict("os.environ", {}, clear=True)
    def test_defaults_to_workspace_directory_in_project(self):
        self.assertEqual(
            get_workspace_root(),
            DEFAULT_WORKSPACE_ROOT.resolve(),
        )
        self.assertEqual(DEFAULT_WORKSPACE_ROOT.name, "workspace")

    def test_environment_variable_overrides_default(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(
                "os.environ",
                {WORKSPACE_ENV_VAR: directory},
                clear=True,
            ):
                self.assertEqual(
                    get_workspace_root(),
                    Path(directory).resolve(),
                )

    @patch.dict("os.environ", {WORKSPACE_ENV_VAR: "   "}, clear=True)
    def test_blank_value_falls_back_to_default(self):
        self.assertEqual(
            get_workspace_root(),
            DEFAULT_WORKSPACE_ROOT.resolve(),
        )

    def test_rejects_filesystem_root(self):
        anchor = Path(Path.cwd().anchor)

        with patch.dict(
            "os.environ",
            {WORKSPACE_ENV_VAR: str(anchor)},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "filesystem root"):
                get_workspace_root()

    def test_rejects_home_directory(self):
        with patch.dict(
            "os.environ",
            {WORKSPACE_ENV_VAR: str(Path.home())},
        ):
            with self.assertRaisesRegex(ValueError, "home directory"):
                get_workspace_root()


if __name__ == "__main__":
    unittest.main()
