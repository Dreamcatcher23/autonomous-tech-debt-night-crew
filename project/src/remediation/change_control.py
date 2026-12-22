from __future__ import annotations

import difflib
import hashlib
import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from src.orchestrator.models import (
    DiffPolicyDecision,
    RollbackResult,
)
from src.utils.path_guard import (
    PathSecurityError,
    is_sensitive_path,
    normalize_relative_path,
    safe_lexical_join,
)


EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git",
        ".scannerwork",
        ".pytest_cache",
        ".venv",
        "__pycache__",
        "node_modules",
        ".omega",
        ".omega-state",
    }
)

MAX_DIFF_TEXT_CHARS = 50_000


class ChangeControlError(RuntimeError):
    """Raised when snapshot, backup, diff, or rollback fails."""


@dataclass(frozen=True)
class FileFingerprint:
    kind: str
    sha256: str | None
    size: int
    link_target: str | None = None


@dataclass(frozen=True)
class ChangeSet:
    modified: tuple[str, ...]
    added: tuple[str, ...]
    deleted: tuple[str, ...]

    @property
    def changed_files(self) -> list[str]:
        return sorted(
            {
                *self.modified,
                *self.added,
                *self.deleted,
            }
        )

    @property
    def total_files(self) -> int:
        return len(self.changed_files)


@dataclass(frozen=True)
class RepositorySnapshot:
    root: Path
    files: dict[str, FileFingerprint]

    @classmethod
    def capture(
        cls,
        root: str | Path,
        *,
        excluded_dirs: set[str] | None = None,
    ) -> "RepositorySnapshot":
        root_path = Path(root).resolve()

        if not root_path.is_dir():
            raise NotADirectoryError(
                f"Repository does not exist: {root_path}"
            )

        excluded = set(EXCLUDED_DIR_NAMES)

        if excluded_dirs:
            excluded.update(excluded_dirs)

        files: dict[str, FileFingerprint] = {}

        for current, dir_names, file_names in os.walk(
            root_path,
            followlinks=False,
        ):
            current_path = Path(current)
            kept_dirs: list[str] = []

            for directory_name in dir_names:
                if directory_name in excluded:
                    continue

                directory_path = current_path / directory_name

                if directory_path.is_symlink():
                    relative = directory_path.relative_to(
                        root_path
                    ).as_posix()
                    try:
                        link_target = os.readlink(directory_path)
                    except OSError as exc:
                        raise ChangeControlError(
                            f"Could not read symlink {relative}: {exc}"
                        ) from exc

                    files[relative] = FileFingerprint(
                        kind="symlink",
                        sha256=None,
                        size=0,
                        link_target=link_target,
                    )
                    continue

                kept_dirs.append(directory_name)

            dir_names[:] = sorted(kept_dirs)

            for file_name in sorted(file_names):
                file_path = current_path / file_name
                relative = file_path.relative_to(
                    root_path
                ).as_posix()

                try:
                    if file_path.is_symlink():
                        files[relative] = FileFingerprint(
                            kind="symlink",
                            sha256=None,
                            size=0,
                            link_target=os.readlink(file_path),
                        )
                    elif file_path.is_file():
                        files[relative] = FileFingerprint(
                            kind="file",
                            sha256=_sha256_file(file_path),
                            size=file_path.stat().st_size,
                        )
                except OSError as exc:
                    raise ChangeControlError(
                        f"Could not snapshot {relative}: {exc}"
                    ) from exc

        return cls(root=root_path, files=files)

    def compare(
        self,
        other: "RepositorySnapshot",
    ) -> ChangeSet:
        if self.root != other.root:
            raise ValueError(
                "Snapshots must refer to the same repository root."
            )

        before_keys = set(self.files)
        after_keys = set(other.files)

        modified = tuple(
            sorted(
                key
                for key in before_keys & after_keys
                if self.files[key] != other.files[key]
            )
        )
        added = tuple(sorted(after_keys - before_keys))
        deleted = tuple(sorted(before_keys - after_keys))

        return ChangeSet(
            modified=modified,
            added=added,
            deleted=deleted,
        )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()

    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)

    return digest.hexdigest()


class BackupManager:
    """Create pre-attempt backups and restore only attempt changes."""

    def __init__(self, backup_root: str | Path) -> None:
        self.backup_root = Path(backup_root).resolve()

    def create_backup(self, repo: str | Path) -> Path:
        repo_path = Path(repo).resolve()

        if not repo_path.is_dir():
            raise NotADirectoryError(
                f"Repository does not exist: {repo_path}"
            )

        if (
            self.backup_root == repo_path
            or repo_path in self.backup_root.parents
        ):
            raise ChangeControlError(
                "Backup root must be outside the target repository."
            )

        self.backup_root.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime(
            "%Y%m%dT%H%M%SZ"
        )
        destination = (
            self.backup_root
            / f"backup-{timestamp}-{uuid.uuid4().hex[:8]}"
        )
        destination.mkdir()
        repo_backup = destination / "repo"

        try:
            shutil.copytree(
                repo_path,
                repo_backup,
                symlinks=True,
                ignore=shutil.ignore_patterns(
                    *sorted(EXCLUDED_DIR_NAMES)
                ),
            )
        except OSError as exc:
            raise ChangeControlError(
                f"Could not create repository backup: {exc}"
            ) from exc

        return repo_backup

    def restore(
        self,
        repo: str | Path,
        backup_repo: str | Path,
        before: RepositorySnapshot,
        after: RepositorySnapshot,
        changes: ChangeSet,
    ) -> RollbackResult:
        repo_path = Path(repo).resolve()
        backup_path = Path(backup_repo).resolve()

        if (
            before.root != repo_path
            or after.root != repo_path
        ):
            return RollbackResult(
                restored=False,
                reason="Snapshot root does not match the target repository.",
            )

        current = RepositorySnapshot.capture(repo_path)

        if current.files != after.files:
            return RollbackResult(
                restored=False,
                reason=(
                    "Target repository changed after the remediation "
                    "attempt; rollback skipped to avoid overwriting "
                    "concurrent edits."
                ),
            )

        try:
            for relative in changes.added:
                destination = safe_lexical_join(
                    repo_path,
                    relative,
                )

                if destination.is_symlink() or destination.is_file():
                    destination.unlink()
                elif destination.is_dir():
                    destination.rmdir()

            for relative in (
                *changes.modified,
                *changes.deleted,
            ):
                source = safe_lexical_join(
                    backup_path,
                    relative,
                )
                destination = safe_lexical_join(
                    repo_path,
                    relative,
                )

                if not (source.is_file() or source.is_symlink()):
                    return RollbackResult(
                        restored=False,
                        reason=(
                            "Backup is missing changed file: "
                            f"{relative}"
                        ),
                    )

                destination.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                if destination.is_symlink() or destination.is_file():
                    destination.unlink()

                if source.is_symlink():
                    os.symlink(
                        os.readlink(source),
                        destination,
                    )
                else:
                    shutil.copy2(source, destination)
        except (OSError, PathSecurityError) as exc:
            return RollbackResult(
                restored=False,
                reason=f"Rollback failed: {exc}",
            )

        return RollbackResult(
            restored=True,
            reason="Restored changed files from the pre-attempt backup.",
        )


@dataclass(frozen=True)
class DiffResult:
    text: str
    changed_line_count: int
    truncated: bool = False


def _read_text_if_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        return ""

    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ChangeControlError(
            f"Could not read file for diff: {path.name}: {exc}"
        ) from exc


def build_diff(
    repo: str | Path,
    backup_repo: str | Path,
    changes: ChangeSet,
) -> DiffResult:
    repo_path = Path(repo).resolve()
    backup_path = Path(backup_repo).resolve()
    diff_lines: list[str] = []
    changed_line_count = 0
    truncated = False

    for relative in changes.changed_files:
        old_path = safe_lexical_join(backup_path, relative)
        new_path = safe_lexical_join(repo_path, relative)
        old_text = _read_text_if_file(old_path)
        new_text = _read_text_if_file(new_path)

        file_diff = list(
            difflib.unified_diff(
                old_text.splitlines(),
                new_text.splitlines(),
                fromfile=f"a/{relative}",
                tofile=f"b/{relative}",
                lineterm="",
            )
        )

        for line in file_diff:
            if line.startswith("+++") or line.startswith("---"):
                continue

            if line.startswith("+") or line.startswith("-"):
                changed_line_count += 1

        if not truncated:
            diff_lines.extend(file_diff)
            current_text = "\n".join(diff_lines)

            if len(current_text) > MAX_DIFF_TEXT_CHARS:
                truncated = True
                diff_lines = [
                    current_text[:MAX_DIFF_TEXT_CHARS]
                    + "\n... [diff truncated]"
                ]

    text = "\n".join(diff_lines)

    if truncated and not text.endswith("[diff truncated]"):
        text += "\n... [diff truncated]"

    return DiffResult(
        text=text,
        changed_line_count=changed_line_count,
        truncated=truncated,
    )


@dataclass(frozen=True)
class ChangePolicy:
    allowed_files: frozenset[str]
    max_files: int = 3
    max_diff_lines: int = 200

    @classmethod
    def create(
        cls,
        allowed_files: set[str] | frozenset[str],
        *,
        max_files: int = 3,
        max_diff_lines: int = 200,
    ) -> "ChangePolicy":
        normalized = frozenset(
            normalize_relative_path(path)
            for path in allowed_files
        )

        return cls(
            allowed_files=normalized,
            max_files=max_files,
            max_diff_lines=max_diff_lines,
        )

    def validate(
        self,
        changes: ChangeSet,
        diff_line_count: int,
    ) -> DiffPolicyDecision:
        if self.max_files <= 0:
            raise ValueError("max_files must be greater than zero.")

        if self.max_diff_lines <= 0:
            raise ValueError(
                "max_diff_lines must be greater than zero."
            )

        changed = changes.changed_files

        if not changed:
            return DiffPolicyDecision(
                ok=False,
                reason="No changes were made.",
                changed_files=[],
                diff_line_count=diff_line_count,
            )

        if len(changed) > self.max_files:
            return DiffPolicyDecision(
                ok=False,
                reason=(
                    f"Too many files changed: {len(changed)} "
                    f"exceeds limit {self.max_files}."
                ),
                changed_files=changed,
                diff_line_count=diff_line_count,
            )

        unexpected = sorted(
            file_path
            for file_path in changed
            if file_path not in self.allowed_files
        )

        if unexpected:
            return DiffPolicyDecision(
                ok=False,
                reason=(
                    "Unrelated files were modified: "
                    + ", ".join(unexpected)
                ),
                changed_files=changed,
                diff_line_count=diff_line_count,
            )

        try:
            sensitive = [
                file_path
                for file_path in changed
                if is_sensitive_path(file_path)
            ]
        except PathSecurityError as exc:
            return DiffPolicyDecision(
                ok=False,
                reason=str(exc),
                changed_files=changed,
                diff_line_count=diff_line_count,
            )

        if sensitive:
            return DiffPolicyDecision(
                ok=False,
                reason=(
                    "Sensitive files were modified: "
                    + ", ".join(sensitive)
                ),
                changed_files=changed,
                diff_line_count=diff_line_count,
            )

        if diff_line_count > self.max_diff_lines:
            return DiffPolicyDecision(
                ok=False,
                reason=(
                    f"Diff is too large: {diff_line_count} changed "
                    f"lines exceeds limit {self.max_diff_lines}."
                ),
                changed_files=changed,
                diff_line_count=diff_line_count,
            )

        return DiffPolicyDecision(
            ok=True,
            reason=None,
            changed_files=changed,
            diff_line_count=diff_line_count,
        )


class GitInspector:
    """Read-only Git status and diff inspection."""

    def __init__(self, repo: str | Path) -> None:
        self.repo = Path(repo).resolve()

    def _run(
        self,
        arguments: list[str],
        timeout: int = 30,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *arguments],
            cwd=self.repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            shell=False,
        )

    def is_git_repo(self) -> bool:
        if not (self.repo / ".git").exists():
            return False

        try:
            result = self._run(
                ["rev-parse", "--is-inside-work-tree"]
            )
        except (OSError, subprocess.TimeoutExpired):
            return False

        return (
            result.returncode == 0
            and result.stdout.strip().lower() == "true"
        )

    def status_porcelain(self) -> str:
        if not self.is_git_repo():
            return ""

        try:
            result = self._run(
                [
                    "status",
                    "--porcelain=v1",
                    "--untracked-files=all",
                ]
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""

        return result.stdout if result.returncode == 0 else ""

    def diff(self) -> str:
        if not self.is_git_repo():
            return ""

        try:
            has_head = (
                self._run(["rev-parse", "--verify", "HEAD"]).returncode
                == 0
            )
            arguments = [
                "diff",
                "--no-ext-diff",
                "--unified=3",
            ]

            if has_head:
                arguments.append("HEAD")

            result = self._run(arguments)
        except (OSError, subprocess.TimeoutExpired):
            return ""

        return result.stdout if result.returncode == 0 else ""
