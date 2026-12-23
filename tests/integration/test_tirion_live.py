"""Opt-in live test for the Tirion integration.

This test starts the real Tirion executable and calls the configured model
provider, so it needs a local Tirion installation and valid provider
credentials. It is skipped unless ``RUN_TIRION_LIVE_TEST=1`` is set.
"""

import os
import tempfile
import unittest
from pathlib import Path

import pytest

from src.integrations.tirion import TirionRunner


@pytest.mark.integration
@unittest.skipUnless(
    os.getenv("RUN_TIRION_LIVE_TEST") == "1",
    "Set RUN_TIRION_LIVE_TEST=1 to run the live Tirion test.",
)
class TestTirionLive(unittest.TestCase):

    def test_read_only_inspection_does_not_modify_files(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            readme = workspace / "README.md"
            readme.write_text(
                "# Live Test Project\n\nA tiny project used to verify "
                "read-only Tirion execution.\n",
                encoding="utf-8",
            )
            before = readme.read_bytes()

            runner = TirionRunner(workspace=workspace, timeout=180)
            result = runner.run(
                "Do not modify, create, or delete any files. "
                "Read README.md and report its project name in one "
                "sentence. Do not guess."
            )

            self.assertTrue(
                result.success,
                f"Tirion execution failed: {result.error}",
            )
            self.assertTrue(result.final_text.strip())
            self.assertEqual(readme.read_bytes(), before)
            self.assertEqual(
                sorted(path.name for path in workspace.iterdir()),
                ["README.md"],
            )


if __name__ == "__main__":
    unittest.main()
