from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from src.orchestrator.models import SonarScanResult
from src.utils.redaction import env_secret_values, redact_secrets


REPORT_TASK_RELATIVE_PATH = Path(".scannerwork") / "report-task.txt"


def read_report_task(workspace: Path) -> dict[str, str]:
    """Read scanner metadata written under .scannerwork/report-task.txt."""

    report_path = Path(workspace).resolve() / REPORT_TASK_RELATIVE_PATH

    if not report_path.is_file():
        return {}

    try:
        content = report_path.read_text(
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return {}

    values: dict[str, str] = {}

    for raw_line in content.splitlines():
        line = raw_line.strip()

        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()

    return values


class SonarScanner:
    """Run the configured SonarQube scanner inside the target repository."""

    def __init__(
        self,
        workspace: str | Path,
        project_key: str,
        host_url: str,
        token: str | None = None,
        command: Sequence[str] | None = None,
        timeout: int = 600,
    ) -> None:
        self.workspace = Path(workspace).resolve()

        if not self.workspace.is_dir():
            raise NotADirectoryError(
                f"Workspace does not exist: {self.workspace}"
            )

        self.project_key = project_key.strip()

        if not self.project_key:
            raise ValueError("SonarQube project key cannot be empty.")

        self.host_url = host_url.rstrip("/")

        if not self.host_url.startswith(("http://", "https://")):
            raise ValueError("Invalid SonarQube host URL.")

        self.token = token or os.environ.get("SONAR_TOKEN")

        if not self.token:
            raise ValueError(
                "SONAR_TOKEN environment variable is missing."
            )

        if timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")

        self.timeout = timeout

        if command:
            self.command = [str(part) for part in command]

            if any(not part.strip() for part in self.command):
                raise ValueError(
                    "Scanner command cannot contain empty parts."
                )
        else:
            self.command = self._default_command()

    @staticmethod
    def _default_command() -> list[str]:
        for candidate in ("sonar-scanner", "sonar-scanner.bat", "pysonar"):
            executable = shutil.which(candidate)

            if executable:
                return [executable]

        raise FileNotFoundError(
            "SonarQube scanner executable was not found. "
            "Configure scanner_command explicitly."
        )

    def run(self) -> SonarScanResult:
        properties = [
            f"-Dsonar.projectKey={self.project_key}",
            f"-Dsonar.host.url={self.host_url}",
            "-Dsonar.sources=.",
            f"-Dsonar.projectBaseDir={self.workspace}",
        ]
        command = [*self.command, *properties]
        env = os.environ.copy()
        env["SONAR_TOKEN"] = self.token

        try:
            completed = subprocess.run(
                command,
                cwd=self.workspace,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                check=False,
                shell=False,
            )
        except subprocess.TimeoutExpired:
            return SonarScanResult(
                success=False,
                exit_code=None,
                task_id=None,
                dashboard_url=None,
                stdout="",
                stderr="",
                error=(
                    f"SonarQube scanner exceeded {self.timeout} "
                    "seconds."
                ),
            )
        except OSError as exc:
            return SonarScanResult(
                success=False,
                exit_code=None,
                task_id=None,
                dashboard_url=None,
                stdout="",
                stderr="",
                error=redact_secrets(
                    f"Could not launch SonarQube scanner: {exc}",
                    [self.token],
                ),
            )

        secrets = [self.token, *env_secret_values()]
        stdout = redact_secrets(completed.stdout or "", secrets)
        stderr = redact_secrets(completed.stderr or "", secrets)

        if completed.returncode != 0:
            return SonarScanResult(
                success=False,
                exit_code=completed.returncode,
                task_id=None,
                dashboard_url=None,
                stdout=stdout,
                stderr=stderr,
                error=(
                    "SonarQube scanner failed with exit code "
                    f"{completed.returncode}."
                ),
            )

        task_info = read_report_task(self.workspace)

        return SonarScanResult(
            success=True,
            exit_code=0,
            task_id=task_info.get("ceTaskId"),
            dashboard_url=task_info.get("dashboardUrl"),
            stdout=stdout,
            stderr=stderr,
            error=None,
        )
