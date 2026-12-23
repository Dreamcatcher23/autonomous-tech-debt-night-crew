from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum

from src.utils.redaction import env_secret_values, redact_secrets


class ErrorCategory(str, Enum):
    CONFIGURATION = "configuration"
    INTEGRATION = "integration"
    TIMEOUT = "timeout"
    VALIDATION = "validation"
    CHANGE_CONTROL = "change_control"
    STORAGE = "storage"
    SHUTDOWN = "shutdown"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ErrorReport:
    error_type: str
    message: str
    category: str
    retryable: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def classify_exception(exc: BaseException) -> ErrorCategory:
    """Classify an exception without importing every integration module."""

    name = type(exc).__name__

    if isinstance(exc, TimeoutError) or "Timeout" in name or "TimeLimit" in name:
        return ErrorCategory.TIMEOUT

    if "Validation" in name or "TestCommand" in name:
        return ErrorCategory.VALIDATION

    if (
        "ChangeControl" in name
        or "PathSecurity" in name
        or "Rollback" in name
        or "TirionRemediation" in name
    ):
        return ErrorCategory.CHANGE_CONTROL

    if "Storage" in name or "SQLite" in name:
        return ErrorCategory.STORAGE

    if "Shutdown" in name or "Interrupted" in name:
        return ErrorCategory.SHUTDOWN

    if (
        "Omega" in name
        or "Sonar" in name
        or "Tirion" in name
        or "Retry" in name
        or "API" in name
    ):
        return ErrorCategory.INTEGRATION

    if (
        "Config" in name
        or isinstance(
            exc,
            (
                ValueError,
                NotADirectoryError,
                FileNotFoundError,
                PermissionError,
            ),
        )
    ):
        return ErrorCategory.CONFIGURATION

    return ErrorCategory.UNKNOWN


def build_error_report(exc: BaseException) -> ErrorReport:
    """Build a redacted, structured error report."""

    message = redact_secrets(
        str(exc) or type(exc).__name__,
        env_secret_values(),
    )
    category = classify_exception(exc)
    retryable = (
        isinstance(exc, (TimeoutError, ConnectionError))
        or category in {ErrorCategory.TIMEOUT, ErrorCategory.INTEGRATION}
    )

    return ErrorReport(
        error_type=type(exc).__name__,
        message=message,
        category=category.value,
        retryable=retryable,
    )
