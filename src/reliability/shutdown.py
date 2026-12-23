from __future__ import annotations

import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from types import FrameType
from typing import Any


class ShutdownController:
    """Coordinate graceful shutdown requests across threads and signals."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason = ""
        self._lock = threading.Lock()

    @property
    def is_requested(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def request_shutdown(self, reason: str = "shutdown requested") -> None:
        with self._lock:
            if not self._event.is_set():
                self._reason = reason.strip() or "shutdown requested"
                self._event.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._event.wait(timeout)

    def reset(self) -> None:
        with self._lock:
            self._event.clear()
            self._reason = ""

    @contextmanager
    def install_signal_handlers(
        self,
        signals: tuple[int, ...] = (signal.SIGINT, signal.SIGTERM),
    ) -> Iterator["ShutdownController"]:
        previous: dict[int, Any] = {}

        def handle_signal(
            signum: int,
            frame: FrameType | None,
        ) -> None:
            self.request_shutdown(f"received signal {signum}")

        try:
            for sig in signals:
                try:
                    previous[sig] = signal.getsignal(sig)
                    signal.signal(sig, handle_signal)
                except (ValueError, OSError):
                    continue

            yield self
        finally:
            for sig, handler in previous.items():
                try:
                    signal.signal(sig, handler)
                except (ValueError, OSError):
                    continue
