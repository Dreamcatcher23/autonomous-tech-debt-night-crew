from __future__ import annotations

import time
from collections.abc import Callable
from types import TracebackType


class ExecutionTimeLimitExceeded(RuntimeError):
    """Raised when an execution deadline has expired."""


class ExecutionDeadline:
    """Track a monotonic execution time budget."""

    def __init__(
        self,
        max_duration_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        label: str = "execution",
    ) -> None:
        if max_duration_seconds <= 0:
            raise ValueError(
                "max_duration_seconds must be greater than zero."
            )

        self.max_duration_seconds = float(max_duration_seconds)
        self.label = label
        self._clock = clock
        self._started_at = self._clock()

    def elapsed(self) -> float:
        return max(0.0, self._clock() - self._started_at)

    def remaining(self) -> float:
        return max(0.0, self.max_duration_seconds - self.elapsed())

    def expired(self) -> bool:
        return self.elapsed() >= self.max_duration_seconds

    def check(self, operation: str = "operation") -> None:
        if self.expired():
            raise ExecutionTimeLimitExceeded(
                f"{operation} exceeded the "
                f"{self.max_duration_seconds} second {self.label} limit."
            )

    def __enter__(self) -> "ExecutionDeadline":
        self.check()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        if exc_type is None:
            self.check()

        return False
