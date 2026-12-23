from __future__ import annotations

import os
import re
from collections.abc import Iterable


_REDACTED = "***" "REDACTED" "***"

_SECRET_PATTERNS = (
    re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+"),
    re.compile(r"(?i)(bearer\s+)\S+"),
    re.compile(
        r"(?i)((?:api[_-]?key|token|secret|password)\s*[:=]\s*)\S+"
    ),
)

_SECRET_ENV_MARKERS = ("TOKEN", "API_KEY", "SECRET", "PASSWORD")


def env_secret_values() -> list[str]:
    """Return values of environment variables that look like credentials."""

    values: list[str] = []

    for name, value in os.environ.items():
        if not value:
            continue

        upper_name = name.upper()

        if any(marker in upper_name for marker in _SECRET_ENV_MARKERS):
            values.append(value)

    return values


def redact_secrets(
    text: str,
    secrets: Iterable[str | None] = (),
) -> str:
    """Redact known secret values and common credential patterns."""

    if not text:
        return text

    redacted = text

    for secret in secrets:
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, _REDACTED)

    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(
            lambda match: match.group(1) + _REDACTED,
            redacted,
        )

    return redacted
