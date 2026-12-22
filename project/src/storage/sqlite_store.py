from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.orchestrator.models import ExecutionRecord, to_jsonable


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    project_key TEXT,
    target_repo TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS execution_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    issue_key TEXT NOT NULL,
    outcome TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    error TEXT,
    record_json TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_execution_records_run_id
    ON execution_records(run_id);

CREATE INDEX IF NOT EXISTS idx_execution_records_issue_key
    ON execution_records(issue_key);

CREATE TABLE IF NOT EXISTS issue_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    issue_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    attempt_number INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    error TEXT,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_issue_attempts_fingerprint
    ON issue_attempts(fingerprint);

CREATE TABLE IF NOT EXISTS checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_checkpoints_run_id
    ON checkpoints(run_id);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    issue_key TEXT,
    event_type TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT,
    created_at TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_events_run_id
    ON events(run_id);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteExecutionStore:
    """Persist Phase 6 runs and complete execution records in SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row

        try:
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(SCHEMA)

    def create_run(
        self,
        run_id: str,
        *,
        project_key: str,
        target_repo: str | Path,
        started_at: str | None = None,
        metadata: dict[str, Any] | None = None,
        status: str = "running",
    ) -> str:
        identifier = run_id.strip()

        if not identifier:
            raise ValueError("run_id cannot be empty.")

        if not status.strip():
            raise ValueError("Run status cannot be empty.")

        started = started_at or utc_now_iso()
        metadata_json = json.dumps(
            to_jsonable(metadata or {}),
            ensure_ascii=False,
            sort_keys=True,
        )

        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO runs (
                    id, started_at, status, project_key,
                    target_repo, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    identifier,
                    started,
                    status,
                    project_key,
                    str(target_repo),
                    metadata_json,
                ),
            )

        return identifier

    def finish_run(
        self,
        run_id: str,
        status: str,
        *,
        finished_at: str | None = None,
    ) -> None:
        if not status.strip():
            raise ValueError("Run status cannot be empty.")

        finished = finished_at or utc_now_iso()

        with self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE runs
                SET status = ?, finished_at = ?
                WHERE id = ?
                """,
                (status, finished, run_id),
            )

            if cursor.rowcount == 0:
                raise KeyError(f"Run not found: {run_id}")

    def record_execution(
        self,
        run_id: str,
        record: ExecutionRecord | dict[str, Any],
    ) -> int:
        if isinstance(record, ExecutionRecord):
            data = record.to_dict()
        elif isinstance(record, dict):
            data = to_jsonable(record)
        else:
            raise TypeError(
                "record must be an ExecutionRecord or a dictionary."
            )

        issue_key = str(data.get("issue_key", "")).strip()
        outcome = str(data.get("outcome", "")).strip()
        started_at = str(data.get("started_at", "")).strip()
        finished_at = str(data.get("finished_at", "")).strip()

        if not issue_key:
            raise ValueError("Execution record issue_key is required.")

        if not outcome:
            raise ValueError("Execution record outcome is required.")

        if not started_at or not finished_at:
            raise ValueError(
                "Execution record timestamps are required."
            )

        error = data.get("error")
        record_json = json.dumps(
            data,
            ensure_ascii=False,
            sort_keys=True,
        )

        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO execution_records (
                        run_id, issue_key, outcome, started_at,
                        finished_at, error, record_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        issue_key,
                        outcome,
                        started_at,
                        finished_at,
                        str(error) if error is not None else None,
                        record_json,
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise KeyError(f"Run not found: {run_id}") from exc

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()

        if row is None:
            return None

        result = dict(row)
        try:
            result["metadata"] = json.loads(
                result.pop("metadata_json", "{}")
            )
        except json.JSONDecodeError:
            result["metadata"] = {}

        return result

    def get_runs(self) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM runs ORDER BY started_at, id"
            ).fetchall()

        results: list[dict[str, Any]] = []

        for row in rows:
            item = dict(row)

            try:
                item["metadata"] = json.loads(
                    item.pop("metadata_json", "{}")
                )
            except json.JSONDecodeError:
                item["metadata"] = {}

            results.append(item)

        return results

    def get_executions(
        self,
        run_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._connection() as connection:
            if run_id is None:
                rows = connection.execute(
                    "SELECT * FROM execution_records ORDER BY id"
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM execution_records
                    WHERE run_id = ?
                    ORDER BY id
                    """,
                    (run_id,),
                ).fetchall()

        results: list[dict[str, Any]] = []

        for row in rows:
            item = dict(row)
            record_json = item.pop("record_json", "{}")

            try:
                item["record"] = json.loads(record_json)
            except json.JSONDecodeError:
                item["record"] = {}

            results.append(item)

        return results

    def get_issue_attempts(
        self,
        fingerprint: str,
    ) -> list[dict[str, Any]]:
        key = fingerprint.strip()

        if not key:
            raise ValueError("fingerprint cannot be empty.")

        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM issue_attempts
                WHERE fingerprint = ?
                ORDER BY id
                """,
                (key,),
            ).fetchall()

        return [dict(row) for row in rows]

    def count_issue_attempts(
        self,
        fingerprint: str,
        *,
        outcomes: set[str] | None = None,
    ) -> int:
        attempts = self.get_issue_attempts(fingerprint)

        if outcomes is not None:
            normalized = {str(outcome).lower() for outcome in outcomes}
            attempts = [
                attempt
                for attempt in attempts
                if str(attempt.get("outcome", "")).lower()
                in normalized
            ]

        return len(attempts)

    def has_successful_attempt(self, fingerprint: str) -> bool:
        attempts = self.get_issue_attempts(fingerprint)

        return any(
            str(attempt.get("outcome", "")).lower() == "accepted"
            for attempt in attempts
        )

    def record_issue_attempt(
        self,
        *,
        run_id: str,
        issue_key: str,
        fingerprint: str,
        attempt_number: int,
        outcome: str,
        started_at: str,
        finished_at: str,
        error: str | None = None,
    ) -> int:
        if not issue_key.strip():
            raise ValueError("issue_key cannot be empty.")

        if not fingerprint.strip():
            raise ValueError("fingerprint cannot be empty.")

        if attempt_number < 1:
            raise ValueError("attempt_number must be at least 1.")

        if not outcome.strip():
            raise ValueError("outcome cannot be empty.")

        if not started_at.strip() or not finished_at.strip():
            raise ValueError("attempt timestamps are required.")

        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO issue_attempts (
                        run_id, issue_key, fingerprint,
                        attempt_number, outcome, started_at,
                        finished_at, error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        issue_key,
                        fingerprint,
                        attempt_number,
                        outcome.lower(),
                        started_at,
                        finished_at,
                        error,
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise KeyError(f"Run not found: {run_id}") from exc

    def record_checkpoint(
        self,
        run_id: str,
        state: str,
        data: dict[str, Any] | None = None,
        *,
        created_at: str | None = None,
    ) -> int:
        if not state.strip():
            raise ValueError("state cannot be empty.")

        created = created_at or utc_now_iso()
        data_json = json.dumps(
            to_jsonable(data or {}),
            ensure_ascii=False,
            sort_keys=True,
        )

        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO checkpoints (
                        run_id, state, created_at, data_json
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (run_id, state, created, data_json),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise KeyError(f"Run not found: {run_id}") from exc

    def get_checkpoints(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM checkpoints
                WHERE run_id = ?
                ORDER BY id
                """,
                (run_id,),
            ).fetchall()

        results: list[dict[str, Any]] = []

        for row in rows:
            item = dict(row)
            data_json = item.pop("data_json", "{}")

            try:
                item["data"] = json.loads(data_json)
            except json.JSONDecodeError:
                item["data"] = {}

            results.append(item)

        return results

    def get_latest_checkpoint(
        self,
        run_id: str,
    ) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM checkpoints
                WHERE run_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (run_id,),
            ).fetchone()

        if row is None:
            return None

        item = dict(row)
        data_json = item.pop("data_json", "{}")

        try:
            item["data"] = json.loads(data_json)
        except json.JSONDecodeError:
            item["data"] = {}

        return item

    def record_event(
        self,
        run_id: str | None,
        event_type: str,
        *,
        level: str = "info",
        message: str | None = None,
        issue_key: str | None = None,
        data: dict[str, Any] | None = None,
        created_at: str | None = None,
    ) -> int:
        if not event_type.strip():
            raise ValueError("event_type cannot be empty.")

        created = created_at or utc_now_iso()
        data_json = json.dumps(
            to_jsonable(data or {}),
            ensure_ascii=False,
            sort_keys=True,
        )

        try:
            with self._connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO events (
                        run_id, issue_key, event_type, level,
                        message, created_at, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        issue_key,
                        event_type,
                        level.lower(),
                        message,
                        created,
                        data_json,
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise KeyError(f"Run not found: {run_id}") from exc

    def get_events(
        self,
        run_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._connection() as connection:
            if run_id is None:
                rows = connection.execute(
                    "SELECT * FROM events ORDER BY id"
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM events
                    WHERE run_id = ?
                    ORDER BY id
                    """,
                    (run_id,),
                ).fetchall()

        results: list[dict[str, Any]] = []

        for row in rows:
            item = dict(row)
            data_json = item.pop("data_json", "{}")

            try:
                item["data"] = json.loads(data_json)
            except json.JSONDecodeError:
                item["data"] = {}

            results.append(item)

        return results

    def recover_interrupted_runs(
        self,
        reason: str = "interrupted",
        *,
        statuses: set[str] | tuple[str, ...] | None = None,
    ) -> int:
        finished = utc_now_iso()
        message = reason.strip() or "interrupted"
        target_statuses = tuple(
            sorted(statuses) if statuses else ("running",)
        )

        if not target_statuses:
            return 0

        placeholders = ", ".join("?" for _ in target_statuses)

        with self._connection() as connection:
            rows = connection.execute(
                f"SELECT id, status FROM runs "
                f"WHERE status IN ({placeholders})",
                target_statuses,
            ).fetchall()

            for row in rows:
                run_id = row["id"]
                previous_status = row["status"]
                connection.execute(
                    """
                    UPDATE runs
                    SET status = ?, finished_at = ?
                    WHERE id = ?
                    """,
                    ("interrupted", finished, run_id),
                )
                connection.execute(
                    """
                    INSERT INTO events (
                        run_id, issue_key, event_type, level,
                        message, created_at, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        None,
                        "run_recovered",
                        "warning",
                        message,
                        finished,
                        json.dumps(
                            {
                                "previous_status": previous_status,
                                "reason": message,
                            },
                            sort_keys=True,
                        ),
                    ),
                )

        return len(rows)

    def close(self) -> None:
        """Close is a no-op because connections are per operation."""
