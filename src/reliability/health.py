from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from src.integrations.sonarqube import SonarQubeClient
from src.integrations.tirion import (
    get_windows_local_app_data,
    is_wsl_environment,
    windows_to_wsl_path,
)
from src.orchestrator.config import PipelineConfig
from src.utils.redaction import env_secret_values, redact_secrets
from src.utils.workspace import WORKSPACE_ENV_VAR, get_workspace_root


@dataclass(frozen=True)
class HealthStatus:
    name: str
    healthy: bool
    details: str
    latency_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_details(text: str) -> str:
    return redact_secrets(text, env_secret_values())


class TirionHealthCheck:
    name = "tirion"

    def __init__(
        self,
        executable: str | Path | None = None,
        *,
        timeout: int = 10,
        run_probe: bool = False,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")

        self.executable = (
            Path(executable) if executable is not None else None
        )
        self.timeout = timeout
        self.run_probe = run_probe

    def _resolve_executable(self) -> Path | None:
        if self.executable is not None:
            return self.executable

        found = shutil.which("tirion")

        if found:
            return Path(found)

        if is_wsl_environment():
            try:
                local_app_data = get_windows_local_app_data()
                candidate = windows_to_wsl_path(
                    local_app_data + r"\Programs\tirion\tirion.exe"
                )
                return candidate if candidate.is_file() else None
            except (OSError, RuntimeError, subprocess.SubprocessError):
                return None

        local_app_data = os.environ.get("LOCALAPPDATA")

        if local_app_data:
            candidate = (
                Path(local_app_data)
                / "Programs"
                / "tirion"
                / "tirion.exe"
            )

            if candidate.is_file():
                return candidate

        return None

    def check(self) -> HealthStatus:
        started_at = time.monotonic()
        executable = self._resolve_executable()

        if executable is None or not executable.is_file():
            return HealthStatus(
                name=self.name,
                healthy=False,
                details="Tirion executable was not found.",
                latency_seconds=time.monotonic() - started_at,
            )

        if self.run_probe:
            try:
                completed = subprocess.run(
                    [str(executable), "--version"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout,
                    check=False,
                    shell=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                return HealthStatus(
                    name=self.name,
                    healthy=False,
                    details=_safe_details(
                        f"Tirion probe failed: {exc}"
                    ),
                    latency_seconds=time.monotonic() - started_at,
                )

            if completed.returncode != 0:
                return HealthStatus(
                    name=self.name,
                    healthy=False,
                    details=(
                        "Tirion probe exited with code "
                        f"{completed.returncode}."
                    ),
                    latency_seconds=time.monotonic() - started_at,
                )

        return HealthStatus(
            name=self.name,
            healthy=True,
            details=f"Tirion executable found: {executable.name}",
            latency_seconds=time.monotonic() - started_at,
        )


class OmegaHealthCheck:
    name = "omega"

    def __init__(
        self,
        omega_root: str | Path,
        *,
        timeout: int = 10,
        require_credentials: bool = True,
        require_workspace: bool = True,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")

        self.omega_root = Path(omega_root).resolve()
        self.timeout = timeout
        self.require_credentials = require_credentials
        self.require_workspace = require_workspace

    def check(self) -> HealthStatus:
        started_at = time.monotonic()
        problems: list[str] = []

        if not self.omega_root.is_dir():
            problems.append("Omega root directory was not found.")

        if not (self.omega_root / "src" / "server.ts").is_file():
            problems.append("Omega server.ts was not found.")

        if not (self.omega_root / "node_modules").is_dir():
            problems.append("Omega node_modules is missing.")

        if shutil.which("npx") is None:
            problems.append("npx was not found in PATH.")

        if (
            self.require_workspace
            and not (self.omega_root / "config" / "omega.json").is_file()
        ):
            problems.append(
                "omega/config/omega.json is missing. Copy "
                "omega/config/omega.example.json to create it."
            )

        if self.require_workspace:
            try:
                workspace = get_workspace_root()
            except ValueError as exc:
                problems.append(str(exc))
            else:
                if not workspace.is_dir():
                    problems.append(
                        "Approved workspace directory does not exist. "
                        f"Create it or set {WORKSPACE_ENV_VAR}."
                    )

        if (
            self.require_credentials
            and not os.environ.get("FIREWORKS_API_KEY")
        ):
            problems.append(
                "FIREWORKS_API_KEY environment variable is missing."
            )

        return HealthStatus(
            name=self.name,
            healthy=not problems,
            details=(
                " ".join(problems)
                if problems
                else "Omega runtime files and prerequisites are present."
            ),
            latency_seconds=time.monotonic() - started_at,
        )


class SonarQubeHealthCheck:
    name = "sonarqube"

    def __init__(
        self,
        client: Any | None = None,
        *,
        host_url: str = "http://localhost:9000",
        project_key: str = "Autonomous-Tech-Debt-Night-Crew",
        timeout: int = 10,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")

        self.client = client
        self.host_url = host_url
        self.project_key = project_key
        self.timeout = timeout

    def check(self) -> HealthStatus:
        started_at = time.monotonic()
        client = self.client

        if client is None:
            try:
                client = SonarQubeClient(
                    host_url=self.host_url,
                    project_key=self.project_key,
                    timeout=self.timeout,
                )
            except ValueError as exc:
                return HealthStatus(
                    name=self.name,
                    healthy=False,
                    details=_safe_details(
                        f"SonarQube client unavailable: {exc}"
                    ),
                    latency_seconds=time.monotonic() - started_at,
                )

        try:
            result = client.get_system_status()
        except Exception as exc:
            return HealthStatus(
                name=self.name,
                healthy=False,
                details=_safe_details(
                    f"SonarQube health check failed: {exc}"
                ),
                latency_seconds=time.monotonic() - started_at,
            )

        if not result.success:
            return HealthStatus(
                name=self.name,
                healthy=False,
                details=_safe_details(
                    f"SonarQube is unavailable: "
                    f"{result.error or 'unknown error'}"
                ),
                latency_seconds=time.monotonic() - started_at,
            )

        data = result.data or {}
        status = str(data.get("status", "")).upper()

        if status != "UP":
            return HealthStatus(
                name=self.name,
                healthy=False,
                details=(
                    "SonarQube reported status "
                    f"{status or 'UNKNOWN'}."
                ),
                latency_seconds=time.monotonic() - started_at,
            )

        return HealthStatus(
            name=self.name,
            healthy=True,
            details="SonarQube is UP.",
            latency_seconds=time.monotonic() - started_at,
        )


class DockerHealthCheck:
    name = "docker"

    def __init__(self, *, timeout: int = 10) -> None:
        if timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")

        self.timeout = timeout

    def check(self) -> HealthStatus:
        started_at = time.monotonic()

        try:
            completed = subprocess.run(
                [
                    "docker",
                    "info",
                    "--format",
                    "{{.ServerVersion}}",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return HealthStatus(
                name=self.name,
                healthy=False,
                details=_safe_details(
                    f"Docker health check failed: {exc}"
                ),
                latency_seconds=time.monotonic() - started_at,
            )

        if completed.returncode != 0:
            output = (
                completed.stderr or completed.stdout or ""
            ).strip()
            details = output or (
                "Docker exited with code "
                f"{completed.returncode}."
            )
            return HealthStatus(
                name=self.name,
                healthy=False,
                details=_safe_details(details),
                latency_seconds=time.monotonic() - started_at,
            )

        version = (completed.stdout or "").strip()
        details = "Docker daemon is reachable"

        if version:
            details += f" (server {version})"

        return HealthStatus(
            name=self.name,
            healthy=True,
            details=details + ".",
            latency_seconds=time.monotonic() - started_at,
        )


class HealthChecker:
    """Run multiple health checks without letting one failure abort all."""

    def __init__(self, checks: Iterable[Any]) -> None:
        self.checks = list(checks)

    def run_all(self) -> list[HealthStatus]:
        statuses: list[HealthStatus] = []

        for check in self.checks:
            name = getattr(check, "name", type(check).__name__)

            try:
                statuses.append(check.check())
            except Exception as exc:
                statuses.append(
                    HealthStatus(
                        name=name,
                        healthy=False,
                        details=_safe_details(
                            "Health check raised "
                            f"{type(exc).__name__}: {exc}"
                        ),
                    )
                )

        return statuses

    def all_healthy(self) -> bool:
        return all(status.healthy for status in self.run_all())


def build_default_health_checks(
    config: PipelineConfig | None = None,
    *,
    sonarqube_client: Any | None = None,
) -> list[Any]:
    """Build checks for Tirion, Omega, SonarQube, and Docker."""

    from src.integrations.omega import OMEGA_ROOT

    active_config = config or PipelineConfig.from_env()

    return [
        TirionHealthCheck(),
        OmegaHealthCheck(OMEGA_ROOT),
        SonarQubeHealthCheck(
            client=sonarqube_client,
            host_url=active_config.sonarqube_host,
            project_key=active_config.sonarqube_project_key,
            timeout=active_config.sonar_timeout,
        ),
        DockerHealthCheck(timeout=active_config.sonar_timeout),
    ]
