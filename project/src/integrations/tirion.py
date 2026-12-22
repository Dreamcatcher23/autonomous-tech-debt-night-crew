
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_MODEL = "accounts/fireworks/models/deepseek-v4p1-flash-1214"
DEFAULT_TIRION_PATH = (
    Path.home()
    / "AppData"
    / "Local"
    / "Programs"
    / "tirion"
    / "tirion.exe"
)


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

        executable = shutil.which("tirion")
        self.executable = (
            Path(executable) if executable else DEFAULT_TIRION_PATH
        )

        if not self.executable.is_file():
            raise FileNotFoundError(
                f"Tirion executable not found: {self.executable}"
            )

        if not self.workspace.is_dir():
            raise NotADirectoryError(
                f"Workspace does not exist: {self.workspace}"
            )

    def run(self, prompt: str) -> TirionResult:
        if not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        command = [
            str(self.executable),
            "-C", str(self.workspace),
            "--mode", "build",
            "--build-provider-profile", "fireworks",
            "--build-base-model", self.model,
            "--prompt", prompt,
            "--access", "workspace",
            "--prompt-permission-mode", "fail-on-ask",
            "--shell-sandbox", "required",
            "--format", "result-json",
            "--timeout", str(self.timeout),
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
                error=f"Tirion process exceeded {self.timeout + 30} seconds.",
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
