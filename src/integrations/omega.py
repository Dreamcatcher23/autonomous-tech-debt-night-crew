from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


from src.utils.workspace import WORKSPACE_ENV_VAR, get_workspace_root


PROJECT_ROOT = Path(__file__).resolve().parents[2]
OMEGA_ROOT = PROJECT_ROOT / "omega"


@dataclass
class OmegaResult:
    success: bool
    content: str
    tool_results: list[dict[str, Any]]
    raw_result: dict[str, Any] | None
    stderr: str
    error: str | None = None


class OmegaRunner:
    def __init__(
        self,
        workspace: str | Path | None = None,
        timeout: int = 240,
        request_workspace: str | Path | None = None,
    ) -> None:
        expected_workspace = get_workspace_root()
        self.workspace = (
            Path(workspace).resolve()
            if workspace is not None
            else expected_workspace
        )
        self.timeout = timeout
        self.npx = shutil.which("npx")

        if not self.npx:
            raise FileNotFoundError("npx was not found in PATH.")

        if not self.workspace.is_dir():
            raise NotADirectoryError(
                f"Workspace does not exist: {self.workspace}. "
                f"Create it or set {WORKSPACE_ENV_VAR}."
            )

        if not (OMEGA_ROOT / "src" / "server.ts").is_file():
            raise FileNotFoundError("Omega server.ts was not found.")

        if not (OMEGA_ROOT / "node_modules").is_dir():
            raise FileNotFoundError(
                "Omega dependencies are missing. Run npm install."
            )

        if self.workspace != expected_workspace:
            raise ValueError(
                "Workspace must match the approved workspace root "
                f"({WORKSPACE_ENV_VAR})."
            )

        self.request_workspace: str | None = None

        if request_workspace is not None:
            candidate = Path(request_workspace).resolve()

            if not candidate.is_dir():
                raise NotADirectoryError(
                    f"Request workspace does not exist: {candidate}"
                )

            if (
                candidate != expected_workspace
                and expected_workspace not in candidate.parents
            ):
                raise ValueError(
                    "Request workspace must be inside the approved "
                    "workspace root."
                )

            self.request_workspace = candidate.relative_to(
                expected_workspace
            ).as_posix()

    def run(self, prompt: str) -> OmegaResult:
        if not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        if not os.environ.get("FIREWORKS_API_KEY"):
            return OmegaResult(
                success=False,
                content="",
                tool_results=[],
                raw_result=None,
                stderr="",
                error="FIREWORKS_API_KEY environment variable is missing.",
            )

        payload: dict[str, Any] = {"input": prompt}
        request_workspace = getattr(self, "request_workspace", None)

        if request_workspace:
            payload["workspace"] = request_workspace

        request = json.dumps(payload)

        command = [
            self.npx,
            "tsx",
            "src/server.ts",
        ]

        # The Node runtime must enforce exactly the boundary Python approved.
        environment = os.environ.copy()
        environment[WORKSPACE_ENV_VAR] = str(self.workspace)

        try:
            completed = subprocess.run(
                command,
                cwd=OMEGA_ROOT,
                input=request,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                check=False,
                shell=False,
                env=environment,
            )
        except subprocess.TimeoutExpired:
            return OmegaResult(
                success=False,
                content="",
                tool_results=[],
                raw_result=None,
                stderr="",
                error=f"Omega process exceeded {self.timeout} seconds.",
            )

        try:
            result = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            return OmegaResult(
                success=False,
                content="",
                tool_results=[],
                raw_result=None,
                stderr=completed.stderr,
                error=f"Invalid JSON from Omega: {exc}",
            )

        success = completed.returncode == 0 and result.get("success") is True

        return OmegaResult(
            success=success,
            content=result.get("content", ""),
            tool_results=result.get("toolResults", []),
            raw_result=result,
            stderr=completed.stderr,
            error=None if success else result.get(
                "error", "Omega execution failed."
            ),
        )
