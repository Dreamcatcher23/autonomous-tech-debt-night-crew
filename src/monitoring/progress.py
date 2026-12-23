from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from src.reliability.logging import get_logger, log_event


ProgressCallback = Callable[[dict[str, Any]], None]


class ProgressReporter:
    """Emit periodic progress payloads through a callback and logger."""

    def __init__(
        self,
        interval_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        callback: ProgressCallback | None = None,
        logger: Any | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError(
                "Progress interval must be greater than zero."
            )

        self.interval_seconds = float(interval_seconds)
        self._clock = clock
        self._callback = callback
        self.logger = logger or get_logger("nightcrew.monitoring")
        self._last_report_at = self._clock()
        self.reports_sent = 0

    def maybe_report(
        self,
        payload: dict[str, Any],
        *,
        force: bool = False,
    ) -> bool:
        now = self._clock()

        if (
            not force
            and now - self._last_report_at < self.interval_seconds
        ):
            return False

        self._last_report_at = now
        self.reports_sent += 1
        log_event(self.logger, "progress_report", **payload)

        if self._callback is not None:
            self._callback(dict(payload))

        return True

    def force_report(self, payload: dict[str, Any]) -> bool:
        return self.maybe_report(payload, force=True)
