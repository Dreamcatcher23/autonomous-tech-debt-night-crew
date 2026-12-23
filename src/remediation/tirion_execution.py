from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.orchestrator.models import (
    RemediationRecommendation,
    RollbackResult,
    SonarIssue,
    SourceContext,
)
from src.remediation.change_control import (
    BackupManager,
    ChangePolicy,
    ChangeSet,
    GitInspector,
    RepositorySnapshot,
    build_diff,
)
from src.utils.path_guard import (
    PathSecurityError,
    is_sensitive_path,
    normalize_relative_path,
)
from src.utils.redaction import env_secret_values, redact_secrets


class TirionRemediationError(RuntimeError):
    """Raised when a Tirion remediation cannot be safely attempted."""


@dataclass
class RemediationAttempt:
    issue_key: str
    runner_success: bool
    runner_error: str | None
    change_control_ok: bool
    change_control_reason: str | None
    changed_files: list[str]
    modified_files: list[str]
    added_files: list[str]
    deleted_files: list[str]
    diff_text: str
    diff_line_count: int
    diff_truncated: bool
    backup_repo: Path | None
    before_snapshot: RepositorySnapshot | None
    after_snapshot: RepositorySnapshot | None
    changes: ChangeSet | None
    restored: bool = False
    git_status: str = ""
    git_diff: str = ""
    runner_exit_code: int | None = None
    runner_session_id: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "runner_success": self.runner_success,
            "runner_error": self.runner_error,
            "runner_exit_code": self.runner_exit_code,
            "runner_session_id": self.runner_session_id,
            "change_control_ok": self.change_control_ok,
            "change_control_reason": self.change_control_reason,
            "changed_files": list(self.changed_files),
            "modified_files": list(self.modified_files),
            "added_files": list(self.added_files),
            "deleted_files": list(self.deleted_files),
            "diff_line_count": self.diff_line_count,
            "diff_truncated": self.diff_truncated,
            "diff_text": self.diff_text,
            "backup_repo": (
                str(self.backup_repo)
                if self.backup_repo is not None
                else None
            ),
            "restored": self.restored,
            "git_status": self.git_status,
            "git_diff": self.git_diff,
        }


class TirionRemediator:
    """Execute Tirion inside the approved target repository only."""

    def __init__(
        self,
        runner: Any,
        target_repo: str | Path,
        *,
        backup_manager: BackupManager | None = None,
        backup_root: str | Path | None = None,
        max_files: int = 3,
        max_diff_lines: int = 200,
    ) -> None:
        self.runner = runner
        self.target_repo = Path(target_repo).resolve()

        if not self.target_repo.is_dir():
            raise NotADirectoryError(
                f"Target repository does not exist: {self.target_repo}"
            )

        runner_workspace = getattr(runner, "workspace", None)

        if runner_workspace is None:
            raise TirionRemediationError(
                "Tirion runner does not expose a workspace."
            )

        if Path(runner_workspace).resolve() != self.target_repo:
            raise TirionRemediationError(
                "Tirion runner workspace does not match the approved "
                "target repository."
            )

        if max_files <= 0:
            raise ValueError("max_files must be greater than zero.")

        if max_diff_lines <= 0:
            raise ValueError(
                "max_diff_lines must be greater than zero."
            )

        self.max_files = max_files
        self.max_diff_lines = max_diff_lines

        if backup_manager is not None:
            self.backup_manager = backup_manager
        else:
            if backup_root is None:
                raise ValueError(
                    "backup_manager or backup_root is required."
                )

            self.backup_manager = BackupManager(backup_root)

        self.git_inspector = GitInspector(self.target_repo)

    def execute(
        self,
        issue: SonarIssue,
        recommendation: RemediationRecommendation,
        context: SourceContext,
    ) -> RemediationAttempt:
        if not issue.relative_path:
            raise TirionRemediationError(
                f"Issue {issue.key} does not identify an affected file."
            )

        try:
            issue_file = normalize_relative_path(
                issue.relative_path
            )
        except PathSecurityError as exc:
            raise TirionRemediationError(str(exc)) from exc

        allowed_files = {issue_file}

        for file_path in recommendation.affected_files:
            try:
                normalized = normalize_relative_path(file_path)
            except PathSecurityError as exc:
                raise TirionRemediationError(str(exc)) from exc

            if is_sensitive_path(normalized):
                raise TirionRemediationError(
                    "Refusing to modify a sensitive file path: "
                    f"{file_path}"
                )

            allowed_files.add(normalized)

        if is_sensitive_path(issue_file):
            raise TirionRemediationError(
                "Refusing to modify a sensitive file path: "
                f"{issue_file}"
            )

        policy = ChangePolicy.create(
            allowed_files,
            max_files=self.max_files,
            max_diff_lines=self.max_diff_lines,
        )

        before = RepositorySnapshot.capture(self.target_repo)
        backup_repo = self.backup_manager.create_backup(
            self.target_repo
        )
        prompt = self._build_prompt(
            issue,
            recommendation,
            context,
            allowed_files,
        )

        runner_result: Any = None
        runner_success = False
        runner_error: str | None = None

        try:
            runner_result = self.runner.run(prompt)
            runner_success = bool(
                getattr(runner_result, "success", False)
            )

            if not runner_success:
                runner_error = redact_secrets(
                    str(
                        getattr(
                            runner_result,
                            "error",
                            None,
                        )
                        or "Tirion remediation failed."
                    ),
                    env_secret_values(),
                )
        except Exception as exc:
            runner_error = redact_secrets(
                f"Tirion execution error: {exc}",
                env_secret_values(),
            )

        after = RepositorySnapshot.capture(self.target_repo)
        changes = before.compare(after)
        diff_result = build_diff(
            self.target_repo,
            backup_repo,
            changes,
        )
        git_status = self.git_inspector.status_porcelain()
        git_diff = self.git_inspector.diff()
        exit_code = getattr(runner_result, "exit_code", None)
        session_id = getattr(runner_result, "session_id", None)

        if not runner_success:
            restored = False
            reason = "Tirion execution failed."

            if changes.changed_files:
                rollback = self.backup_manager.restore(
                    self.target_repo,
                    backup_repo,
                    before,
                    after,
                    changes,
                )
                restored = rollback.restored

                if not rollback.restored:
                    runner_error = (
                        (runner_error or "")
                        + " Rollback warning: "
                        + rollback.reason
                    ).strip()

            return self._attempt(
                issue_key=issue.key,
                runner_success=False,
                runner_error=runner_error,
                change_control_ok=False,
                change_control_reason=reason,
                changes=changes,
                diff_result=diff_result,
                backup_repo=backup_repo,
                before=before,
                after=after,
                restored=restored,
                git_status=git_status,
                git_diff=git_diff,
                exit_code=exit_code,
                session_id=session_id,
            )

        decision = policy.validate(
            changes,
            diff_result.changed_line_count,
        )

        if not decision.ok:
            restored = False
            reason = (
                decision.reason
                or "Change control rejected the remediation."
            )

            if changes.changed_files:
                rollback = self.backup_manager.restore(
                    self.target_repo,
                    backup_repo,
                    before,
                    after,
                    changes,
                )
                restored = rollback.restored

                if not rollback.restored:
                    reason = (
                        f"{reason} Rollback warning: "
                        f"{rollback.reason}"
                    )

            return self._attempt(
                issue_key=issue.key,
                runner_success=True,
                runner_error=None,
                change_control_ok=False,
                change_control_reason=reason,
                changes=changes,
                diff_result=diff_result,
                backup_repo=backup_repo,
                before=before,
                after=after,
                restored=restored,
                git_status=git_status,
                git_diff=git_diff,
                exit_code=exit_code,
                session_id=session_id,
            )

        return self._attempt(
            issue_key=issue.key,
            runner_success=True,
            runner_error=None,
            change_control_ok=True,
            change_control_reason=None,
            changes=changes,
            diff_result=diff_result,
            backup_repo=backup_repo,
            before=before,
            after=after,
            restored=False,
            git_status=git_status,
            git_diff=git_diff,
            exit_code=exit_code,
            session_id=session_id,
        )

    def rollback(self, attempt: RemediationAttempt) -> RollbackResult:
        if (
            attempt.before_snapshot is None
            or attempt.after_snapshot is None
            or attempt.changes is None
            or attempt.backup_repo is None
        ):
            return RollbackResult(
                restored=False,
                reason=(
                    "Remediation attempt does not contain rollback "
                    "metadata."
                ),
            )

        if not attempt.changes.changed_files:
            return RollbackResult(
                restored=True,
                reason="No changes to restore.",
            )

        return self.backup_manager.restore(
            self.target_repo,
            attempt.backup_repo,
            attempt.before_snapshot,
            attempt.after_snapshot,
            attempt.changes,
        )

    @staticmethod
    def _attempt(
        *,
        issue_key: str,
        runner_success: bool,
        runner_error: str | None,
        change_control_ok: bool,
        change_control_reason: str | None,
        changes: ChangeSet,
        diff_result: Any,
        backup_repo: Path,
        before: RepositorySnapshot,
        after: RepositorySnapshot,
        restored: bool,
        git_status: str,
        git_diff: str,
        exit_code: int | None,
        session_id: str | None,
    ) -> RemediationAttempt:
        return RemediationAttempt(
            issue_key=issue_key,
            runner_success=runner_success,
            runner_error=runner_error,
            change_control_ok=change_control_ok,
            change_control_reason=change_control_reason,
            changed_files=changes.changed_files,
            modified_files=list(changes.modified),
            added_files=list(changes.added),
            deleted_files=list(changes.deleted),
            diff_text=diff_result.text,
            diff_line_count=diff_result.changed_line_count,
            diff_truncated=diff_result.truncated,
            backup_repo=backup_repo,
            before_snapshot=before,
            after_snapshot=after,
            changes=changes,
            restored=restored,
            git_status=git_status,
            git_diff=git_diff,
            runner_exit_code=exit_code,
            runner_session_id=session_id,
        )

    @staticmethod
    def _build_prompt(
        issue: SonarIssue,
        recommendation: RemediationRecommendation,
        context: SourceContext,
        allowed_files: set[str],
    ) -> str:
        allowed_text = "\n".join(
            f"- {file_path}"
            for file_path in sorted(allowed_files)
        )
        changes_text = "\n".join(
            f"- {change}"
            for change in recommendation.proposed_changes
        )

        return f"""You are performing a controlled technical debt remediation.

Issue key: {issue.key}
Rule: {issue.rule}
Severity: {issue.severity}
Message: {issue.message}
Affected file: {issue.relative_path}
Line: {issue.line if issue.line is not None else "unknown"}

Allowed files (do not modify any other file):
{allowed_text}

Remediation recommendation:
Summary: {recommendation.summary}
Root cause: {recommendation.root_cause}
Proposed changes:
{changes_text}
Rationale: {recommendation.rationale}

Source context:
```text
{context.numbered_content()}
```

Constraints:
- Only modify the allowed files listed above.
- Make the smallest safe change that resolves the issue.
- Do not create, delete, or modify any other file.
- Do not read or print .env files, credentials, tokens, keys, or other secrets.
- Do not run destructive git commands, commit, push, or merge.
- Do not disable tests or security checks.
- If you cannot safely resolve the issue, make no changes and explain why.
"""
