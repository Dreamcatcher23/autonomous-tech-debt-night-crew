from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.monitoring.progress import ProgressReporter
from src.orchestrator.models import to_jsonable
from src.reliability.errors import build_error_report
from src.reliability.limits import ExecutionDeadline
from src.reliability.logging import get_logger, log_event
from src.reliability.retry import RetryPolicy
from src.reliability.shutdown import ShutdownController


DEFAULT_AUTONOMOUS_DURATION_SECONDS = 21600.0
DEFAULT_POLL_INTERVAL_SECONDS = 300.0
DEFAULT_PROGRESS_INTERVAL_SECONDS = 60.0


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class AutonomousRunResult:
    run_id: str
    mode: str
    status: str
    stop_reason: str
    cycles: int
    failed_cycles: int
    no_op_cycles: int
    accepted: int
    rejected: int
    failed: int
    skipped: int
    dry_run: int
    progress_reports: int
    started_at: str
    finished_at: str
    elapsed_seconds: float
    error: str | None = None
    last_outcome: str | None = None
    last_issue_key: str | None = None
    last_error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return to_jsonable(self)


class AutonomousRunner:
    """Run bounded continuous technical-debt monitoring cycles."""

    def __init__(
        self,
        pipeline: Any,
        store: Any | None = None,
        *,
        duration_seconds: float = DEFAULT_AUTONOMOUS_DURATION_SECONDS,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        progress_interval_seconds: float = DEFAULT_PROGRESS_INTERVAL_SECONDS,
        max_cycles: int | None = None,
        max_issues_per_cycle: int = 1,
        short_mode: bool = False,
        shutdown_controller: ShutdownController | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], Any] = time.sleep,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
        progress_reporter: ProgressReporter | None = None,
        logger: Any | None = None,
        retry_policy: RetryPolicy | None = None,
        project_key: str | None = None,
        target_repo: str | Path | None = None,
    ) -> None:
        if not callable(getattr(pipeline, "run_once", None)):
            raise ValueError(
                "pipeline must expose a callable run_once method."
            )

        resolved_store = store

        if resolved_store is None:
            resolved_store = getattr(pipeline, "store", None)

        if resolved_store is None:
            raise ValueError(
                "An execution store is required for autonomous runs."
            )

        for method_name in (
            "create_run",
            "finish_run",
            "record_checkpoint",
        ):
            if not callable(getattr(resolved_store, method_name, None)):
                raise ValueError(
                    f"Execution store is missing {method_name}()."
                )

        if duration_seconds <= 0:
            raise ValueError(
                "duration_seconds must be greater than zero."
            )

        if poll_interval_seconds <= 0:
            raise ValueError(
                "poll_interval_seconds must be greater than zero."
            )

        if progress_interval_seconds <= 0:
            raise ValueError(
                "progress_interval_seconds must be greater than zero."
            )

        if max_cycles is not None and max_cycles < 1:
            raise ValueError("max_cycles must be at least 1 or None.")

        if max_issues_per_cycle < 1:
            raise ValueError(
                "max_issues_per_cycle must be at least 1."
            )

        if not callable(clock) or not callable(sleep_fn):
            raise ValueError("clock and sleep_fn must be callable.")

        self.pipeline = pipeline
        self.store = resolved_store
        self.duration_seconds = float(duration_seconds)
        self.poll_interval_seconds = float(poll_interval_seconds)
        self.progress_interval_seconds = float(
            progress_interval_seconds
        )
        self.max_cycles = max_cycles
        self.max_issues_per_cycle = max_issues_per_cycle
        self.short_mode = short_mode
        self.mode = "short" if short_mode else "autonomous"
        self.shutdown_controller = (
            shutdown_controller or ShutdownController()
        )
        self.clock = clock
        self.sleep_fn = sleep_fn
        self.logger = logger or get_logger("nightcrew.monitoring")
        self.retry_policy = retry_policy or RetryPolicy()

        pipeline_config = getattr(pipeline, "config", None)
        self.project_key = project_key or getattr(
            pipeline_config,
            "sonarqube_project_key",
            "unknown",
        )
        self.target_repo = str(
            target_repo
            if target_repo is not None
            else getattr(pipeline_config, "target_repo", "")
        )
        self.progress_reporter = progress_reporter or ProgressReporter(
            progress_interval_seconds,
            clock=clock,
            callback=progress_callback,
            logger=self.logger,
        )

    def _audit(
        self,
        run_id: str,
        event_type: str,
        *,
        level: str = "info",
        message: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        recorder = getattr(self.store, "record_event", None)

        if not callable(recorder):
            return

        try:
            recorder(
                run_id,
                event_type,
                level=level,
                message=message,
                data=data or {},
            )
        except Exception:
            pass

    @staticmethod
    def _outcome_value(record: Any) -> str:
        outcome = getattr(record, "outcome", None)

        if hasattr(outcome, "value"):
            return str(outcome.value).lower()

        return str(outcome or "unknown").lower()

    def _progress_payload(
        self,
        run_id: str,
        deadline: ExecutionDeadline,
        metrics: dict[str, Any],
        *,
        status: str | None = None,
        stop_reason: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "run_id": run_id,
            "mode": self.mode,
            "elapsed_seconds": round(deadline.elapsed(), 3),
            "remaining_seconds": round(deadline.remaining(), 3),
            "cycles": metrics["cycles"],
            "failed_cycles": metrics["failed_cycles"],
            "no_op_cycles": metrics["no_op_cycles"],
            "accepted": metrics["accepted"],
            "rejected": metrics["rejected"],
            "failed": metrics["failed"],
            "skipped": metrics["skipped"],
            "dry_run": metrics["dry_run"],
            "last_outcome": metrics["last_outcome"],
            "last_issue_key": metrics["last_issue_key"],
        }

        if status is not None:
            payload["status"] = status

        if stop_reason is not None:
            payload["stop_reason"] = stop_reason

        if metrics.get("last_error"):
            payload["last_error"] = metrics["last_error"]

        return payload

    def _build_result(
        self,
        *,
        run_id: str,
        status: str,
        stop_reason: str,
        metrics: dict[str, Any],
        progress_reports: int,
        started_at: str,
        finished_at: str,
        elapsed_seconds: float,
        error: str | None,
        metadata: dict[str, Any],
    ) -> AutonomousRunResult:
        return AutonomousRunResult(
            run_id=run_id,
            mode=self.mode,
            status=status,
            stop_reason=stop_reason,
            cycles=metrics["cycles"],
            failed_cycles=metrics["failed_cycles"],
            no_op_cycles=metrics["no_op_cycles"],
            accepted=metrics["accepted"],
            rejected=metrics["rejected"],
            failed=metrics["failed"],
            skipped=metrics["skipped"],
            dry_run=metrics["dry_run"],
            progress_reports=progress_reports,
            started_at=started_at,
            finished_at=finished_at,
            elapsed_seconds=elapsed_seconds,
            error=error,
            last_outcome=metrics.get("last_outcome"),
            last_issue_key=metrics.get("last_issue_key"),
            last_error=metrics.get("last_error"),
            metadata=metadata,
        )

    def run(self) -> AutonomousRunResult:
        run_id = uuid.uuid4().hex
        started_at = _utc_now()
        metrics: dict[str, Any] = {
            "cycles": 0,
            "failed_cycles": 0,
            "no_op_cycles": 0,
            "accepted": 0,
            "rejected": 0,
            "failed": 0,
            "skipped": 0,
            "dry_run": 0,
            "last_outcome": None,
            "last_issue_key": None,
            "last_error": None,
        }
        metadata: dict[str, Any] = {
            "mode": self.mode,
            "short_mode": self.short_mode,
            "duration_seconds": self.duration_seconds,
            "poll_interval_seconds": self.poll_interval_seconds,
            "progress_interval_seconds": (
                self.progress_reporter.interval_seconds
            ),
            "max_cycles": self.max_cycles,
            "max_issues_per_cycle": self.max_issues_per_cycle,
        }
        status = "completed"
        stop_reason = "duration_expired"
        error_message: str | None = None
        deadline: ExecutionDeadline | None = None
        run_created = False
        consecutive_failures = 0

        try:
            recover = getattr(
                self.store,
                "recover_interrupted_runs",
                None,
            )

            if callable(recover):
                try:
                    recovered = recover(
                        "interrupted autonomous monitoring run",
                        statuses=("running", "monitoring"),
                    )

                    if recovered:
                        log_event(
                            self.logger,
                            "interrupted_runs_recovered",
                            level="WARNING",
                            recovered_runs=recovered,
                        )
                except Exception:
                    pass

            self.store.create_run(
                run_id,
                project_key=self.project_key,
                target_repo=self.target_repo,
                started_at=started_at,
                metadata=metadata,
                status="monitoring",
            )
            run_created = True
            self.store.record_checkpoint(
                run_id,
                "autonomous_started",
                metadata,
            )
            self._audit(
                run_id,
                "autonomous_started",
                data=metadata,
            )
            log_event(
                self.logger,
                "autonomous_started",
                run_id=run_id,
                **metadata,
            )
            deadline = ExecutionDeadline(
                self.duration_seconds,
                clock=self.clock,
            )
            self.progress_reporter.force_report(
                self._progress_payload(run_id, deadline, metrics)
            )

            while True:
                if self.shutdown_controller.is_requested:
                    status = "interrupted"
                    stop_reason = "shutdown_requested"
                    break

                if deadline.expired():
                    status = "completed"
                    stop_reason = "duration_expired"
                    break

                if (
                    self.max_cycles is not None
                    and metrics["cycles"] >= self.max_cycles
                ):
                    status = "completed"
                    stop_reason = "max_cycles_reached"
                    break

                metrics["cycles"] += 1
                cycle = metrics["cycles"]
                self.store.record_checkpoint(
                    run_id,
                    "cycle_started",
                    {"cycle": cycle},
                )
                self._audit(
                    run_id,
                    "cycle_started",
                    data={"cycle": cycle},
                )
                log_event(
                    self.logger,
                    "cycle_started",
                    run_id=run_id,
                    cycle=cycle,
                )

                try:
                    raw_records = self.pipeline.run_once(
                        max_issues=self.max_issues_per_cycle
                    )
                    records = (
                        list(raw_records)
                        if raw_records is not None
                        else []
                    )
                except Exception as exc:
                    metrics["failed_cycles"] += 1
                    consecutive_failures += 1
                    report = build_error_report(exc)
                    metrics["last_error"] = report.message
                    self.store.record_checkpoint(
                        run_id,
                        "cycle_failed",
                        {
                            "cycle": cycle,
                            "error": report.to_dict(),
                        },
                    )
                    self._audit(
                        run_id,
                        "cycle_failed",
                        level="error",
                        message=report.message,
                        data={
                            "cycle": cycle,
                            "error": report.to_dict(),
                        },
                    )
                    log_event(
                        self.logger,
                        "cycle_failed",
                        level="ERROR",
                        run_id=run_id,
                        cycle=cycle,
                        error=report.to_dict(),
                    )
                    self.progress_reporter.maybe_report(
                        self._progress_payload(
                            run_id,
                            deadline,
                            metrics,
                        )
                    )

                    if self.shutdown_controller.is_requested:
                        status = "interrupted"
                        stop_reason = "shutdown_requested"
                        break

                    if deadline.expired():
                        status = "completed"
                        stop_reason = "duration_expired"
                        break

                    if (
                        self.max_cycles is not None
                        and metrics["cycles"] >= self.max_cycles
                    ):
                        status = "completed"
                        stop_reason = "max_cycles_reached"
                        break

                    backoff = self.retry_policy.delay_for_retry(
                        consecutive_failures
                    )
                    remaining = deadline.remaining()

                    if remaining <= 0:
                        status = "completed"
                        stop_reason = "duration_expired"
                        break

                    delay = min(backoff, remaining)
                    self.sleep_fn(delay)
                    continue

                consecutive_failures = 0
                cycle_outcomes = [
                    self._outcome_value(record)
                    for record in records
                ]

                for record, outcome in zip(records, cycle_outcomes):
                    if outcome == "accepted":
                        metrics["accepted"] += 1
                    elif outcome == "rejected":
                        metrics["rejected"] += 1
                    elif outcome == "failed":
                        metrics["failed"] += 1
                    elif outcome == "skipped":
                        metrics["skipped"] += 1
                    elif outcome == "dry_run":
                        metrics["dry_run"] += 1

                    metrics["last_outcome"] = outcome
                    metrics["last_issue_key"] = getattr(
                        record,
                        "issue_key",
                        None,
                    )

                if not records:
                    metrics["last_outcome"] = "no_op"

                no_remediation_required = (
                    not records
                    or all(
                        outcome == "skipped"
                        for outcome in cycle_outcomes
                    )
                )

                if no_remediation_required:
                    metrics["no_op_cycles"] += 1
                    self._audit(
                        run_id,
                        "no_remediation_required",
                        message=(
                            "No remediation was required in this cycle."
                        ),
                        data={
                            "cycle": cycle,
                            "records": len(records),
                        },
                    )
                    log_event(
                        self.logger,
                        "no_remediation_required",
                        run_id=run_id,
                        cycle=cycle,
                        records=len(records),
                    )

                self.store.record_checkpoint(
                    run_id,
                    "cycle_completed",
                    {
                        "cycle": cycle,
                        "outcomes": cycle_outcomes,
                        "issue_keys": [
                            getattr(record, "issue_key", None)
                            for record in records
                        ],
                        "no_remediation_required": (
                            no_remediation_required
                        ),
                    },
                )
                self._audit(
                    run_id,
                    "cycle_completed",
                    data={
                        "cycle": cycle,
                        "outcomes": cycle_outcomes,
                        "no_remediation_required": (
                            no_remediation_required
                        ),
                    },
                )
                log_event(
                    self.logger,
                    "cycle_completed",
                    run_id=run_id,
                    cycle=cycle,
                    outcomes=cycle_outcomes,
                    no_remediation_required=no_remediation_required,
                )
                self.progress_reporter.maybe_report(
                    self._progress_payload(
                        run_id,
                        deadline,
                        metrics,
                    )
                )

                if self.shutdown_controller.is_requested:
                    status = "interrupted"
                    stop_reason = "shutdown_requested"
                    break

                if (
                    self.max_cycles is not None
                    and metrics["cycles"] >= self.max_cycles
                ):
                    status = "completed"
                    stop_reason = "max_cycles_reached"
                    break

                if deadline.expired():
                    status = "completed"
                    stop_reason = "duration_expired"
                    break

                remaining = deadline.remaining()

                if remaining <= 0:
                    status = "completed"
                    stop_reason = "duration_expired"
                    break

                self.sleep_fn(
                    min(self.poll_interval_seconds, remaining)
                )

            if metrics["failed_cycles"] > 0 and status == "completed":
                status = "completed_with_failures"

            finished_at = _utc_now()
            elapsed_seconds = deadline.elapsed()
            self.store.record_checkpoint(
                run_id,
                "autonomous_finished",
                {
                    "status": status,
                    "stop_reason": stop_reason,
                    **metrics,
                },
            )
            self.store.finish_run(
                run_id,
                status,
                finished_at=finished_at,
            )
            self._audit(
                run_id,
                "autonomous_finished",
                data={
                    "status": status,
                    "stop_reason": stop_reason,
                    **metrics,
                },
            )
            log_event(
                self.logger,
                "autonomous_finished",
                run_id=run_id,
                status=status,
                stop_reason=stop_reason,
                **metrics,
            )
            self.progress_reporter.force_report(
                self._progress_payload(
                    run_id,
                    deadline,
                    metrics,
                    status=status,
                    stop_reason=stop_reason,
                )
            )
            return self._build_result(
                run_id=run_id,
                status=status,
                stop_reason=stop_reason,
                metrics=metrics,
                progress_reports=self.progress_reporter.reports_sent,
                started_at=started_at,
                finished_at=finished_at,
                elapsed_seconds=elapsed_seconds,
                error=error_message,
                metadata=metadata,
            )
        except Exception as exc:
            report = build_error_report(exc)
            status = "failed"
            stop_reason = "error"
            error_message = report.message
            metrics["last_error"] = report.message
            finished_at = _utc_now()
            elapsed_seconds = (
                deadline.elapsed() if deadline is not None else 0.0
            )

            if run_created:
                try:
                    self.store.record_checkpoint(
                        run_id,
                        "autonomous_failed",
                        {"error": report.to_dict()},
                    )
                    self._audit(
                        run_id,
                        "autonomous_failed",
                        level="error",
                        message=report.message,
                        data={"error": report.to_dict()},
                    )
                    self.store.finish_run(
                        run_id,
                        "failed",
                        finished_at=finished_at,
                    )
                except Exception:
                    pass

            log_event(
                self.logger,
                "autonomous_failed",
                level="ERROR",
                run_id=run_id,
                error=report.to_dict(),
            )
            return self._build_result(
                run_id=run_id,
                status=status,
                stop_reason=stop_reason,
                metrics=metrics,
                progress_reports=self.progress_reporter.reports_sent,
                started_at=started_at,
                finished_at=finished_at,
                elapsed_seconds=elapsed_seconds,
                error=error_message,
                metadata=metadata,
            )
