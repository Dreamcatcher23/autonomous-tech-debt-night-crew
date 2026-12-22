from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.orchestrator.models import (
    RemediationRecommendation,
    SonarIssue,
    SourceContext,
)
from src.utils.path_guard import (
    PathSecurityError,
    is_sensitive_path,
    normalize_relative_path,
)
from src.utils.redaction import env_secret_values, redact_secrets


class OmegaAnalysisError(RuntimeError):
    """Raised when Omega does not return a usable recommendation."""


class OmegaAnalyzer:
    """Request and validate a structured remediation recommendation."""

    def __init__(
        self,
        runner: Any,
        target_repo: str | Path,
        *,
        repositories_root: str | Path | None = None,
        max_context_chars: int = 12_000,
    ) -> None:
        self.runner = runner
        self.target_repo = Path(target_repo).resolve()
        self.repositories_root = (
            Path(repositories_root).resolve()
            if repositories_root is not None
            else self.target_repo.parent
        )

        if max_context_chars <= 0:
            raise ValueError(
                "max_context_chars must be greater than zero."
            )

        self.max_context_chars = max_context_chars

        try:
            self.repo_relative_path = (
                self.target_repo
                .relative_to(self.repositories_root)
                .as_posix()
            )
        except ValueError:
            self.repo_relative_path = self.target_repo.name

    def build_prompt(
        self,
        issue: SonarIssue,
        context: SourceContext,
    ) -> str:
        numbered_context = context.numbered_content()

        if len(numbered_context) > self.max_context_chars:
            numbered_context = (
                numbered_context[: self.max_context_chars]
                + "\n... [context truncated]"
            )

        line_label = (
            str(issue.line)
            if issue.line is not None
            else "unknown"
        )

        return f"""You are analyzing a SonarQube technical debt issue for a controlled remediation workflow.

Target repository: {self.repo_relative_path}
Issue key: {issue.key}
Rule: {issue.rule}
Severity: {issue.severity}
Type: {issue.issue_type}
Message: {issue.message}
Affected file (relative to target repository): {issue.relative_path}
Line: {line_label}
Effort: {issue.effort or "unknown"}

Source context:
```text
{numbered_context}
```

Instructions:
- Analyze only the provided issue and source context. Use read-only tools if you need additional file context.
- Use paths relative to the target repository when calling read-only tools.
- Do not modify, create, or delete files.
- Do not read or print .env files, credentials, tokens, keys, or other secrets.
- Return only a JSON object with these fields:
  - issue_key: string, exactly "{issue.key}"
  - summary: concise string
  - root_cause: concise string
  - proposed_changes: non-empty list of strings
  - affected_files: list of repository-relative file paths using POSIX separators
  - risk_level: "low", "medium", or "high"
  - tests_to_run: list of strings
  - rationale: string
  - confidence: number between 0 and 1 (optional)
- Do not wrap the JSON in Markdown fences.
"""

    def analyze(
        self,
        issue: SonarIssue,
        context: SourceContext,
    ) -> RemediationRecommendation:
        prompt = self.build_prompt(issue, context)
        result = self.runner.run(prompt)

        if not getattr(result, "success", False):
            error = getattr(result, "error", None) or (
                "Omega analysis failed."
            )
            raise OmegaAnalysisError(
                redact_secrets(
                    str(error),
                    env_secret_values(),
                )
            )

        content = getattr(result, "content", "")

        if not isinstance(content, str) or not content.strip():
            raise OmegaAnalysisError(
                "Omega returned an empty analysis response."
            )

        payload = self._parse_json(content)

        try:
            recommendation = RemediationRecommendation.from_dict(
                payload
            )
        except ValueError as exc:
            raise OmegaAnalysisError(
                f"Invalid Omega recommendation: {exc}"
            ) from exc

        if recommendation.issue_key != issue.key:
            raise OmegaAnalysisError(
                "Omega recommendation issue_key mismatch: "
                f"expected {issue.key}, got "
                f"{recommendation.issue_key}"
            )

        validated_files: list[str] = []

        for file_path in recommendation.affected_files:
            try:
                normalized = normalize_relative_path(file_path)
            except PathSecurityError as exc:
                raise OmegaAnalysisError(
                    f"Invalid affected file path from Omega: {file_path}"
                ) from exc

            if is_sensitive_path(normalized):
                raise OmegaAnalysisError(
                    "Omega recommendation references a sensitive path: "
                    f"{file_path}"
                )

            validated_files.append(normalized)

        recommendation.affected_files = validated_files

        return recommendation

    @staticmethod
    def _parse_json(content: str) -> dict[str, Any]:
        text = content.strip()

        if text.startswith("```"):
            lines = text.splitlines()

            if lines and lines[0].startswith("```"):
                lines = lines[1:]

            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]

            text = "\n".join(lines).strip()

        start = text.find("{")
        end = text.rfind("}")

        if start == -1 or end == -1 or end < start:
            raise OmegaAnalysisError(
                "Omega response did not contain a JSON object."
            )

        try:
            payload = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise OmegaAnalysisError(
                f"Omega returned invalid JSON: {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise OmegaAnalysisError(
                "Omega response must be a JSON object."
            )

        return payload
