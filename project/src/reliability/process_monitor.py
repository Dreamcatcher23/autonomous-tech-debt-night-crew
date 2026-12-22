from __future__ import annotations

import subprocess
import threading
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class ProcessInfo:
    pid: int | None
    label: str
    returncode: int | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ProcessMonitor:
    """Track child processes and terminate them during shutdown."""

    def __init__(self) -> None:
        self._processes: dict[int, tuple[Any, str]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(process: Any) -> int:
        pid = getattr(process, "pid", None)

        if isinstance(pid, int):
            return pid

        return id(process)

    def register(self, process: Any, label: str) -> int:
        key = self._key(process)

        with self._lock:
            self._processes[key] = (process, label)

        return key

    def unregister(self, process: Any) -> bool:
        key = self._key(process)

        with self._lock:
            return self._processes.pop(key, None) is not None

    def active_processes(self) -> list[Any]:
        with self._lock:
            return [process for process, _ in self._processes.values()]

    def snapshot(self) -> list[ProcessInfo]:
        with self._lock:
            items = list(self._processes.items())

        result: list[ProcessInfo] = []

        for key, (process, label) in items:
            try:
                returncode = process.poll()
            except Exception:
                returncode = None

            pid = getattr(process, "pid", key)
            result.append(
                ProcessInfo(
                    pid=pid if isinstance(pid, int) else None,
                    label=label,
                    returncode=returncode,
                )
            )

        return result

    def terminate_all(self, timeout: float = 5.0) -> list[str]:
        if timeout < 0:
            raise ValueError("timeout cannot be negative.")

        with self._lock:
            items = list(self._processes.values())

        messages: list[str] = []

        for process, label in items:
            try:
                if process.poll() is not None:
                    messages.append(f"{label} already exited")
                    continue

                process.terminate()
                messages.append(f"terminated {label}")

                try:
                    process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    process.kill()
                    messages.append(f"killed {label}")
            except Exception as exc:
                messages.append(f"failed to stop {label}: {exc}")
            finally:
                self.unregister(process)

        return messages
