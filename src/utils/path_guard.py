from __future__ import annotations

import re
from pathlib import Path


class PathSecurityError(ValueError):
    """Raised when a path violates the approved workspace boundary."""


SENSITIVE_DIR_NAMES = frozenset(
    {
        ".git",
        ".omega",
        ".omega-state",
        "secrets",
        "credentials",
    }
)

SENSITIVE_FILE_NAMES = frozenset(
    {
        ".env",
        "credentials",
        "secrets",
        "id_rsa",
        "id_ed25519",
    }
)

SENSITIVE_EXTENSIONS = frozenset({".pem", ".key", ".p12", ".pfx"})


def normalize_relative_path(relative_path: str | Path) -> str:
    """Normalize a repository-relative path and reject unsafe forms."""

    raw = str(relative_path).replace("\\", "/").strip()

    if not raw:
        raise PathSecurityError("Path cannot be empty.")

    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise PathSecurityError(
            f"Absolute paths are not allowed: {relative_path}"
        )

    parts = [part for part in raw.split("/") if part not in ("", ".")]

    if not parts:
        raise PathSecurityError("Path must name a file or directory.")

    if any(part == ".." for part in parts):
        raise PathSecurityError(
            f"Path traversal is not allowed: {relative_path}"
        )

    return "/".join(parts)


def is_sensitive_path(relative_path: str | Path) -> bool:
    """Return True for paths that may contain credentials or local state."""

    normalized = normalize_relative_path(relative_path)
    parts = normalized.split("/")

    if any(part in SENSITIVE_DIR_NAMES for part in parts):
        return True

    name = parts[-1].lower()

    if name == ".env" or name.startswith(".env."):
        return True

    if name in SENSITIVE_FILE_NAMES:
        return True

    return Path(name).suffix.lower() in SENSITIVE_EXTENSIONS


def is_within(root: Path, path: Path) -> bool:
    root_resolved = Path(root).resolve()
    path_resolved = Path(path).resolve()

    return (
        path_resolved == root_resolved
        or root_resolved in path_resolved.parents
    )


def resolve_within(root: Path, relative_path: str | Path) -> Path:
    """Resolve a path under root, rejecting traversal and symlink escapes."""

    root_resolved = Path(root).resolve()
    normalized = normalize_relative_path(relative_path)
    candidate = (root_resolved / normalized).resolve()

    if not is_within(root_resolved, candidate):
        raise PathSecurityError(
            f"Path escapes approved root: {relative_path}"
        )

    return candidate


def safe_lexical_join(root: Path, relative_path: str | Path) -> Path:
    """Join a relative path without following the final symlink."""

    root_resolved = Path(root).resolve()
    normalized = normalize_relative_path(relative_path)
    candidate = root_resolved / normalized
    parent_resolved = candidate.parent.resolve()

    if (
        parent_resolved != root_resolved
        and root_resolved not in parent_resolved.parents
    ):
        raise PathSecurityError(
            f"Path parent escapes approved root: {relative_path}"
        )

    return candidate
