from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from src.utils.workspace import PROJECT_ROOT, get_workspace_root


DEFAULT_TARGET_NAME = "sample-target"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "nightcrew.db"
DEFAULT_BACKUP_ROOT = PROJECT_ROOT / "backups"


def default_target_repo() -> Path:
    """Default target: a repository inside the approved workspace root."""

    return get_workspace_root() / DEFAULT_TARGET_NAME

DEFAULT_SONAR_HOST = "http://localhost:9000"
DEFAULT_SONAR_PROJECT_KEY = "Night-Crew-Remediation-Sandbox"
DEFAULT_TEST_COMMAND = ("pytest", "-q")
DEFAULT_SCANNER_COMMAND = ("pysonar",)


def _split_command(value: str) -> tuple[str, ...]:
    parts = shlex.split(value, posix=False)
    cleaned = tuple(
        part.strip('"') for part in parts if part.strip('"')
    )

    if not cleaned:
        raise ValueError("Command environment variable cannot be empty.")

    return cleaned


def _parse_bool(value: str) -> bool:
    normalized = value.strip().lower()

    if normalized in {"1", "true", "yes", "on"}:
        return True

    if normalized in {"0", "false", "no", "off"}:
        return False

    raise ValueError(f"Expected a boolean value, got: {value!r}")


@dataclass
class PipelineConfig:
    target_repo: Path = field(default_factory=default_target_repo)
    sonarqube_host: str = DEFAULT_SONAR_HOST
    sonarqube_project_key: str = DEFAULT_SONAR_PROJECT_KEY
    test_command: tuple[str, ...] = DEFAULT_TEST_COMMAND
    validation_commands: tuple[tuple[str, ...], ...] = field(
        default_factory=tuple
    )
    scanner_command: tuple[str, ...] = DEFAULT_SCANNER_COMMAND
    omega_timeout: int = 240
    tirion_timeout: int = 300
    sonar_timeout: int = 30
    sonar_scan_timeout: int = 600
    ce_wait_timeout: int = 120
    ce_poll_interval: float = 2.0
    test_timeout: int = 300
    max_files_changed: int = 3
    max_diff_lines: int = 200
    context_radius: int = 20
    max_context_lines: int = 80
    max_file_bytes: int = 128_000
    db_path: Path = DEFAULT_DB_PATH
    backup_root: Path = DEFAULT_BACKUP_ROOT
    dry_run: bool = False
    max_attempts_per_issue: int = 2
    retry_max_attempts: int = 3
    retry_base_delay: float = 1.0
    retry_max_delay: float = 30.0
    retry_jitter: float = 0.2
    execution_time_limit_seconds: float = 1800.0
    log_level: str = "INFO"
    autonomous_duration_seconds: float = 21600.0
    poll_interval_seconds: float = 300.0
    progress_interval_seconds: float = 60.0
    autonomous_max_cycles: int | None = None

    def validate(self) -> None:
        self.target_repo = Path(self.target_repo).resolve()
        self.db_path = Path(self.db_path).resolve()
        self.backup_root = Path(self.backup_root).resolve()

        if not self.target_repo.is_dir():
            raise NotADirectoryError(
                f"Target repository does not exist: {self.target_repo}"
            )

        if not self.sonarqube_host.startswith(
            ("http://", "https://")
        ):
            raise ValueError("Invalid SonarQube host URL.")

        if not self.sonarqube_project_key.strip():
            raise ValueError("SonarQube project key cannot be empty.")

        if not self.test_command:
            raise ValueError("A test command must be configured.")

        if not self.scanner_command:
            raise ValueError("A SonarQube scanner command must be configured.")

        positive_values = {
            "omega_timeout": self.omega_timeout,
            "tirion_timeout": self.tirion_timeout,
            "sonar_timeout": self.sonar_timeout,
            "sonar_scan_timeout": self.sonar_scan_timeout,
            "ce_wait_timeout": self.ce_wait_timeout,
            "test_timeout": self.test_timeout,
            "max_files_changed": self.max_files_changed,
            "max_diff_lines": self.max_diff_lines,
            "max_context_lines": self.max_context_lines,
            "max_file_bytes": self.max_file_bytes,
            "max_attempts_per_issue": self.max_attempts_per_issue,
            "retry_max_attempts": self.retry_max_attempts,
            "execution_time_limit_seconds": (
                self.execution_time_limit_seconds
            ),
        }

        for name, value in positive_values.items():
            if value <= 0:
                raise ValueError(
                    f"Configuration value '{name}' must be greater than zero."
                )

        if self.ce_poll_interval <= 0:
            raise ValueError(
                "Configuration value 'ce_poll_interval' must be greater than zero."
            )

        if self.context_radius < 0:
            raise ValueError(
                "Configuration value 'context_radius' cannot be negative."
            )

        autonomous_positive = {
            "autonomous_duration_seconds": (
                self.autonomous_duration_seconds
            ),
            "poll_interval_seconds": self.poll_interval_seconds,
            "progress_interval_seconds": (
                self.progress_interval_seconds
            ),
        }

        for name, value in autonomous_positive.items():
            if value <= 0:
                raise ValueError(
                    f"Configuration value '{name}' must be greater than zero."
                )

        if (
            self.autonomous_max_cycles is not None
            and self.autonomous_max_cycles < 1
        ):
            raise ValueError(
                "Configuration value 'autonomous_max_cycles' must be "
                "at least 1 or None."
            )

        if self.retry_base_delay < 0:
            raise ValueError(
                "Configuration value 'retry_base_delay' cannot be negative."
            )

        if self.retry_max_delay < self.retry_base_delay:
            raise ValueError(
                "Configuration value 'retry_max_delay' must be greater "
                "than or equal to 'retry_base_delay'."
            )

        if not 0 <= self.retry_jitter <= 1:
            raise ValueError(
                "Configuration value 'retry_jitter' must be between 0 and 1."
            )

        normalized_log_level = self.log_level.upper()

        if normalized_log_level not in {
            "DEBUG",
            "INFO",
            "WARNING",
            "ERROR",
            "CRITICAL",
        }:
            raise ValueError(
                f"Invalid log level: {self.log_level!r}"
            )

        self.log_level = normalized_log_level

        if (
            self.backup_root == self.target_repo
            or self.target_repo in self.backup_root.parents
        ):
            raise ValueError(
                "Backup root must be outside the target repository."
            )

    @classmethod
    def from_env(cls) -> "PipelineConfig":
        config = cls()

        if value := os.environ.get("NIGHTCREW_TARGET_REPO"):
            config.target_repo = Path(value)

        if value := os.environ.get("SONAR_HOST_URL"):
            config.sonarqube_host = value

        project_key = os.environ.get(
            "NIGHTCREW_SONAR_PROJECT_KEY"
        ) or os.environ.get("SONAR_PROJECT_KEY")

        if project_key:
            config.sonarqube_project_key = project_key

        if value := os.environ.get("NIGHTCREW_TEST_COMMAND"):
            config.test_command = _split_command(value)

        if value := os.environ.get("NIGHTCREW_SCANNER_COMMAND"):
            config.scanner_command = _split_command(value)

        if value := os.environ.get("NIGHTCREW_DB_PATH"):
            config.db_path = Path(value)

        if value := os.environ.get("NIGHTCREW_BACKUP_ROOT"):
            config.backup_root = Path(value)

        integer_settings = {
            "NIGHTCREW_OMEGA_TIMEOUT": "omega_timeout",
            "NIGHTCREW_TIRION_TIMEOUT": "tirion_timeout",
            "NIGHTCREW_SONAR_TIMEOUT": "sonar_timeout",
            "NIGHTCREW_SONAR_SCAN_TIMEOUT": "sonar_scan_timeout",
            "NIGHTCREW_CE_WAIT_TIMEOUT": "ce_wait_timeout",
            "NIGHTCREW_TEST_TIMEOUT": "test_timeout",
            "NIGHTCREW_MAX_FILES_CHANGED": "max_files_changed",
            "NIGHTCREW_MAX_DIFF_LINES": "max_diff_lines",
            "NIGHTCREW_MAX_ATTEMPTS_PER_ISSUE": (
                "max_attempts_per_issue"
            ),
            "NIGHTCREW_RETRY_MAX_ATTEMPTS": "retry_max_attempts",
            "NIGHTCREW_AUTONOMOUS_MAX_CYCLES": (
                "autonomous_max_cycles"
            ),
        }

        for env_name, attribute in integer_settings.items():
            if value := os.environ.get(env_name):
                try:
                    setattr(config, attribute, int(value))
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid integer for {env_name}: {value!r}"
                    ) from exc

        if value := os.environ.get("NIGHTCREW_CE_POLL_INTERVAL"):
            try:
                config.ce_poll_interval = float(value)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid float for NIGHTCREW_CE_POLL_INTERVAL: {value!r}"
                ) from exc

        float_settings = {
            "NIGHTCREW_RETRY_BASE_DELAY": "retry_base_delay",
            "NIGHTCREW_RETRY_MAX_DELAY": "retry_max_delay",
            "NIGHTCREW_RETRY_JITTER": "retry_jitter",
            "NIGHTCREW_EXECUTION_TIME_LIMIT": (
                "execution_time_limit_seconds"
            ),
            "NIGHTCREW_AUTONOMOUS_DURATION_SECONDS": (
                "autonomous_duration_seconds"
            ),
            "NIGHTCREW_POLL_INTERVAL_SECONDS": (
                "poll_interval_seconds"
            ),
            "NIGHTCREW_PROGRESS_INTERVAL_SECONDS": (
                "progress_interval_seconds"
            ),
        }

        for env_name, attribute in float_settings.items():
            if value := os.environ.get(env_name):
                try:
                    setattr(config, attribute, float(value))
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid float for {env_name}: {value!r}"
                    ) from exc

        if value := os.environ.get("NIGHTCREW_LOG_LEVEL"):
            config.log_level = value

        if value := os.environ.get("NIGHTCREW_DRY_RUN"):
            config.dry_run = _parse_bool(value)

        return config
