
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_MODEL = "accounts/fireworks/models/deepseek-v4p1-flash-1214"


def is_wsl_environment() -> bool:
    """Detect whether Python is running inside WSL."""
    try:
        return "microsoft" in platform.uname().release.lower()
    except OSError:
        return False


def get_windows_local_app_data() -> str:
    """Retrieve the Windows LOCALAPPDATA directory from WSL."""
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$env:LOCALAPPDATA",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=True,
    )

    path = result.stdout.strip()

    if not path:
        raise RuntimeError("Could not determine Windows LOCALAPPDATA.")

    return path


def windows_to_wsl_path(windows_path: str) -> Path:
    """Convert a Windows filesystem path into a WSL filesystem path."""
    result = subprocess.run(
        ["wslpath", "-u", windows_path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=True,
    )

    path = result.stdout.strip()

    if not path:
        raise RuntimeError(
            f"Could not convert Windows path: {windows_path}"
        )

    return Path(path)


def wsl_to_windows_path(wsl_path: Path) -> str:
    """Convert a WSL filesystem path into a Windows filesystem path."""
    result = subprocess.run(
        ["wslpath", "-w", str(wsl_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=True,
    )

    path = result.stdout.strip()

    if not path:
        raise RuntimeError(
            f"Could not convert WSL path: {wsl_path}"
        )

    return path


@dataclass
class TirionResult:
    success: bool
    exit_code: int | None
    final_text: str
    session_id: str | None
    provider: str | None
    model: str | None
    raw_result: dict[str, Any] | None
    stderr: str
    error: str | None = None


class TirionRunner:
    def __init__(
        self,
        workspace: str | Path,
        model: str = DEFAULT_MODEL,
        timeout: int = 300,
    ) -> None:
        self.workspace = Path(workspace).resolve()
        self.model = model
        self.timeout = timeout
        self.is_wsl = is_wsl_environment()

        if not self.workspace.is_dir():
            raise NotADirectoryError(
                f"Workspace does not exist: {self.workspace}"
            )

        executable = shutil.which("tirion")

        if executable:
            self.executable = Path(executable)

        elif self.is_wsl:
            local_app_data = get_windows_local_app_data()

            windows_executable = (
                local_app_data
                + r"\Programs\tirion\tirion.exe"
            )

            self.executable = windows_to_wsl_path(
                windows_executable
            )

        else:
            local_app_data = os.environ.get("LOCALAPPDATA")

            if not local_app_data:
                raise RuntimeError(
                    "LOCALAPPDATA environment variable is missing."
                )

            self.executable = (
                Path(local_app_data)
                / "Programs"
                / "tirion"
                / "tirion.exe"
            )

        if not self.executable.is_file():
            raise FileNotFoundError(
                f"Tirion executable not found: {self.executable}"
            )

    def run(self, prompt: str) -> TirionResult:
        if not prompt or not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        workspace_path = (
            wsl_to_windows_path(self.workspace)
            if self.is_wsl
            else str(self.workspace)
        )

        command = [
            str(self.executable),
            "-C",
            workspace_path,
            "--mode",
            "build",
            "--build-provider-profile",
            "fireworks",
            "--build-base-model",
            self.model,
            "--prompt",
            prompt,
            "--access",
            "workspace",
            "--prompt-permission-mode",
            "fail-on-ask",
            "--shell-sandbox",
            "required",
            "--format",
            "result-json",
            "--timeout",
            str(self.timeout),
            "--no-subagents",
        ]

        try:
            completed = subprocess.run(
                command,
                cwd=self.workspace,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout + 30,
                check=False,
                shell=False,
            )

        except subprocess.TimeoutExpired:
            return TirionResult(
                success=False,
                exit_code=None,
                final_text="",
                session_id=None,
                provider=None,
                model=None,
                raw_result=None,
                stderr="",
                error=(
                    f"Tirion process exceeded "
                    f"{self.timeout + 30} seconds."
                ),
            )

        except OSError as exc:
            return TirionResult(
                success=False,
                exit_code=None,
                final_text="",
                session_id=None,
                provider=None,
                model=None,
                raw_result=None,
                stderr="",
                error=f"Could not launch Tirion: {exc}",
            )

        try:
            result = json.loads(completed.stdout)

        except json.JSONDecodeError as exc:
            return TirionResult(
                success=False,
                exit_code=completed.returncode,
                final_text="",
                session_id=None,
                provider=None,
                model=None,
                raw_result=None,
                stderr=completed.stderr,
                error=f"Invalid JSON from Tirion: {exc}",
            )

        outcome = result.get("outcome", {})

        success = (
            completed.returncode == 0
            and outcome.get("status") == "completed"
        )

        return TirionResult(
            success=success,
            exit_code=completed.returncode,
            final_text=result.get("final_text", ""),
            session_id=result.get("session_id"),
            provider=result.get("provider"),
            model=result.get("effective_model"),
            raw_result=result,
            stderr=completed.stderr,
            error=None if success else (
                f"Tirion did not complete successfully. "
                f"Outcome: {outcome.get('status')}; "
                f"exit code: {completed.returncode}"
            ),
        )
