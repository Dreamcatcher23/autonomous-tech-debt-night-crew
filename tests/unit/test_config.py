import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.orchestrator.config import PipelineConfig


class TestPipelineConfig(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_directory.name)
        self.target_repo = self.root / "repo"
        self.target_repo.mkdir()
        self.backup_root = self.root / "backups"

    def tearDown(self):
        self.temp_directory.cleanup()

    def make_config(self, **overrides):
        values = {
            "target_repo": self.target_repo,
            "backup_root": self.backup_root,
            "db_path": self.root / "nightcrew.db",
        }
        values.update(overrides)
        return PipelineConfig(**values)

    def test_default_target_follows_workspace_root(self):
        with patch.dict(
            os.environ,
            {"NIGHTCREW_WORKSPACE_ROOT": str(self.root)},
            clear=True,
        ):
            config = PipelineConfig()

        self.assertEqual(
            config.target_repo,
            self.root.resolve() / "sample-target",
        )

    def test_valid_configuration(self):
        config = self.make_config()
        config.validate()

        self.assertEqual(config.target_repo, self.target_repo.resolve())
        self.assertEqual(config.backup_root, self.backup_root.resolve())
        self.assertEqual(config.autonomous_duration_seconds, 21600.0)
        self.assertEqual(config.poll_interval_seconds, 300.0)
        self.assertEqual(config.progress_interval_seconds, 60.0)
        self.assertIsNone(config.autonomous_max_cycles)

    def test_missing_target_repo_is_rejected(self):
        config = self.make_config(
            target_repo=self.root / "missing"
        )

        with self.assertRaises(NotADirectoryError):
            config.validate()

    def test_invalid_values_are_rejected(self):
        cases = [
            {"sonarqube_host": "invalid-host"},
            {"sonarqube_project_key": " "},
            {"max_files_changed": 0},
            {"max_diff_lines": 0},
            {"ce_poll_interval": 0},
            {"backup_root": self.target_repo / "backups"},
            {"max_attempts_per_issue": 0},
            {"retry_max_attempts": 0},
            {"retry_base_delay": -1},
            {"retry_base_delay": 5, "retry_max_delay": 1},
            {"retry_jitter": 1.5},
            {"execution_time_limit_seconds": 0},
            {"log_level": "verbose"},
            {"autonomous_duration_seconds": 0},
            {"poll_interval_seconds": 0},
            {"progress_interval_seconds": 0},
            {"autonomous_max_cycles": 0},
        ]

        for overrides in cases:
            with self.subTest(overrides=overrides):
                config = self.make_config(**overrides)

                with self.assertRaises(ValueError):
                    config.validate()

    @patch.dict(
        os.environ,
        {
            "SONAR_HOST_URL": "http://sonar.example:9000",
            "NIGHTCREW_SONAR_PROJECT_KEY": "custom-project",
            "NIGHTCREW_TEST_COMMAND": "pytest -q",
            "NIGHTCREW_SCANNER_COMMAND": "pysonar",
            "NIGHTCREW_MAX_FILES_CHANGED": "5",
            "NIGHTCREW_CE_POLL_INTERVAL": "0.5",
            "NIGHTCREW_MAX_ATTEMPTS_PER_ISSUE": "4",
            "NIGHTCREW_RETRY_MAX_ATTEMPTS": "6",
            "NIGHTCREW_RETRY_BASE_DELAY": "0.25",
            "NIGHTCREW_RETRY_MAX_DELAY": "10",
            "NIGHTCREW_RETRY_JITTER": "0.1",
            "NIGHTCREW_EXECUTION_TIME_LIMIT": "600",
            "NIGHTCREW_LOG_LEVEL": "debug",
            "NIGHTCREW_AUTONOMOUS_DURATION_SECONDS": "120",
            "NIGHTCREW_POLL_INTERVAL_SECONDS": "15",
            "NIGHTCREW_PROGRESS_INTERVAL_SECONDS": "30",
            "NIGHTCREW_AUTONOMOUS_MAX_CYCLES": "3",
            "NIGHTCREW_DRY_RUN": "true",
        },
        clear=True,
    )
    def test_environment_overrides(self):
        config = PipelineConfig.from_env()

        self.assertEqual(
            config.sonarqube_host,
            "http://sonar.example:9000",
        )
        self.assertEqual(
            config.sonarqube_project_key,
            "custom-project",
        )
        self.assertEqual(config.test_command, ("pytest", "-q"))
        self.assertEqual(config.scanner_command, ("pysonar",))
        self.assertEqual(config.max_files_changed, 5)
        self.assertEqual(config.ce_poll_interval, 0.5)
        self.assertEqual(config.max_attempts_per_issue, 4)
        self.assertEqual(config.retry_max_attempts, 6)
        self.assertEqual(config.retry_base_delay, 0.25)
        self.assertEqual(config.retry_max_delay, 10.0)
        self.assertEqual(config.retry_jitter, 0.1)
        self.assertEqual(config.execution_time_limit_seconds, 600.0)
        self.assertEqual(config.autonomous_duration_seconds, 120.0)
        self.assertEqual(config.poll_interval_seconds, 15.0)
        self.assertEqual(config.progress_interval_seconds, 30.0)
        self.assertEqual(config.autonomous_max_cycles, 3)
        self.assertTrue(config.dry_run)
        # The default target lives in the (not yet created) workspace.
        config.target_repo = self.target_repo
        config.validate()
        self.assertEqual(config.log_level, "DEBUG")

    @patch.dict(
        os.environ,
        {"NIGHTCREW_MAX_FILES_CHANGED": "not-a-number"},
        clear=True,
    )
    def test_invalid_environment_integer(self):
        with self.assertRaises(ValueError):
            PipelineConfig.from_env()


if __name__ == "__main__":
    unittest.main()
