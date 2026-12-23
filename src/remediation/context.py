from __future__ import annotations

import hashlib
from pathlib import Path

from src.orchestrator.models import SonarIssue, SourceContext
from src.utils.path_guard import (
    PathSecurityError,
    is_sensitive_path,
    resolve_within,
)


class ContextRetrievalError(RuntimeError):
    """Raised when safe source context cannot be retrieved."""


class ContextRetriever:
    """Read bounded source context from an approved repository."""

    def __init__(
        self,
        target_repo: str | Path,
        *,
        context_radius: int = 20,
        max_lines: int = 80,
        max_file_bytes: int = 128_000,
    ) -> None:
        self.target_repo = Path(target_repo).resolve()

        if not self.target_repo.is_dir():
            raise NotADirectoryError(
                f"Target repository does not exist: {self.target_repo}"
            )

        if context_radius < 0:
            raise ValueError("context_radius cannot be negative.")

        if max_lines <= 0:
            raise ValueError("max_lines must be greater than zero.")

        if max_file_bytes <= 0:
            raise ValueError("max_file_bytes must be greater than zero.")

        self.context_radius = context_radius
        self.max_lines = max_lines
        self.max_file_bytes = max_file_bytes

    def retrieve(self, issue: SonarIssue) -> SourceContext:
        if not issue.relative_path:
            raise ContextRetrievalError(
                f"Issue {issue.key} does not identify an affected file."
            )

        try:
            sensitive = is_sensitive_path(issue.relative_path)
        except PathSecurityError as exc:
            raise ContextRetrievalError(str(exc)) from exc

        if sensitive:
            raise ContextRetrievalError(
                "Refusing to read a sensitive file path: "
                f"{issue.relative_path}"
            )

        try:
            path = resolve_within(
                self.target_repo,
                issue.relative_path,
            )
        except PathSecurityError as exc:
            raise ContextRetrievalError(str(exc)) from exc

        if not path.is_file():
            raise ContextRetrievalError(
                f"Affected file does not exist: {issue.relative_path}"
            )

        size = path.stat().st_size

        if size > self.max_file_bytes:
            raise ContextRetrievalError(
                f"Affected file exceeds the {self.max_file_bytes} byte "
                f"read limit: {issue.relative_path}"
            )

        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ContextRetrievalError(
                f"Could not read affected file: {exc}"
            ) from exc

        if b"\x00" in data[:4096]:
            raise ContextRetrievalError(
                f"Affected file appears to be binary: {issue.relative_path}"
            )

        text = data.decode("utf-8", errors="replace")
        lines = text.splitlines()
        total_lines = len(lines)

        if total_lines == 0:
            start_line = 1
            end_line = 0
            content = ""
        elif issue.line is None or issue.line <= 0:
            start_line = 1
            end_line = min(total_lines, self.max_lines)
            content = "\n".join(lines[start_line - 1 : end_line])
        else:
            center = min(issue.line, total_lines)
            start_line = max(1, center - self.context_radius)
            end_line = min(
                total_lines,
                center + self.context_radius,
            )

            if end_line - start_line + 1 > self.max_lines:
                half = self.max_lines // 2
                start_line = max(1, center - half)
                end_line = min(
                    total_lines,
                    start_line + self.max_lines - 1,
                )
                start_line = max(
                    1,
                    end_line - self.max_lines + 1,
                )

            content = "\n".join(
                lines[start_line - 1 : end_line]
            )

        return SourceContext(
            file_path=issue.relative_path,
            start_line=start_line,
            end_line=end_line,
            content=content,
            total_lines=total_lines,
            sha256=hashlib.sha256(data).hexdigest(),
        )
