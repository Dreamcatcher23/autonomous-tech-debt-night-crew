from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, TextIO

from src.utils.redaction import env_secret_values, redact_secrets


REDACTED = "[REDACTED]"
_SENSITIVE_KEY_MARKERS = (
    "token",
    "secret",
    "password",
    "api_key",
    "apikey",
    "authorization",
    "credential",
)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS)


def _sanitize_value(value: Any, secrets: list[str]) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}

        for key, item in value.items():
            key_text = str(key)

            if _is_sensitive_key(key_text):
                sanitized[key_text] = REDACTED
            else:
                sanitized[key_text] = _sanitize_value(item, secrets)

        return sanitized

    if isinstance(value, (list, tuple, set)):
        return [_sanitize_value(item, secrets) for item in value]

    if isinstance(value, Path):
        return str(value)

    if isinstance(value, Enum):
        return value.value

    if isinstance(value, str):
        return redact_secrets(value, secrets)

    return value


class JsonFormatter(logging.Formatter):
    """Render log records as redacted JSON objects."""

    def __init__(self) -> None:
        super().__init__()

    def format(self, record: logging.LogRecord) -> str:
        secrets = env_secret_values()
        event = getattr(record, "event", None) or record.getMessage()
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(
                record.created,
                tz=timezone.utc,
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": redact_secrets(str(event), secrets),
            "message": redact_secrets(record.getMessage(), secrets),
        }
        fields = getattr(record, "fields", None)

        if isinstance(fields, dict) and fields:
            payload["fields"] = _sanitize_value(fields, secrets)

        if record.exc_info:
            payload["exception"] = redact_secrets(
                self.formatException(record.exc_info),
                secrets,
            )

        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )


def get_logger(name: str = "nightcrew") -> logging.Logger:
    logger = logging.getLogger(name)

    if not logger.handlers:
        logger.addHandler(logging.NullHandler())

    return logger


def configure_logging(
    level: str = "INFO",
    *,
    stream: TextIO | None = None,
    logger_name: str = "nightcrew",
) -> logging.Logger:
    """Configure one redacting JSON stream handler on the named logger."""

    logger = logging.getLogger(logger_name)
    numeric_level = getattr(logging, level.upper(), None)

    if not isinstance(numeric_level, int):
        raise ValueError(f"Invalid log level: {level!r}")

    logger.setLevel(numeric_level)
    logger.propagate = False

    for existing in list(logger.handlers):
        if getattr(existing, "_nightcrew_handler", False):
            logger.removeHandler(existing)

    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter())
    handler._nightcrew_handler = True  # type: ignore[attr-defined]
    logger.addHandler(handler)

    return logger


def log_event(
    logger: logging.Logger,
    event: str,
    *,
    level: str = "INFO",
    message: str | None = None,
    **fields: Any,
) -> None:
    """Emit a structured event through the supplied logger."""

    numeric_level = getattr(logging, level.upper(), None)

    if not isinstance(numeric_level, int):
        raise ValueError(f"Invalid log level: {level!r}")

    logger.log(
        numeric_level,
        message or event,
        extra={
            "event": event,
            "fields": fields,
        },
    )
