from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.integrations.omega import (
    DEFAULT_WORKSPACE as OMEGA_DEFAULT_WORKSPACE,
    OmegaRunner,
)
from src.integrations.sonar_scanner import SonarScanner
from src.integrations.sonarqube import SonarQubeClient
from src.integrations.tirion import TirionRunner
from src.orchestrator.config import Phase6Config
from src.orchestrator.models import (
    ExecutionRecord,
    Outcome,
    RemediationRecommendation,
    SonarIssue,
    SourceContext,
    TestResult,
)
from src.quality.sonar_verifier import SonarQubeVerifier
from src.remediation.change_control import BackupManager
from src.remediation.context import ContextRetriever
from src.remediation.omega_analysis import OmegaAnalyzer
from src.remediation.prioritizer import IssuePrioritizer
from src.remediation.tirion_execution import (
    RemediationAttempt,
    TirionRemediator,
)
from src.remediation.validation import (
    RemediationValidator,
    TestRunner,
)
from src.reliability.deduplication import (
    RemediationGuard,
    issue_fingerprint,
)
from src.reliability.errors import build_error_report
from src.reliability.limits import (
    ExecutionDeadline,
    ExecutionTimeLimitExceeded,
)
from src.reliability.logging import get_logger, log_event
from src.reliability.retry import (
    RetryExhaustedError,
    RetryPolicy,
    retry_call,
)
from src.reliability.shutdown import ShutdownController
from src.storage.sqlite_store import SQLiteExecutionStore
from src.utils.redaction import env_secret_values, redact_secrets


class PipelineError(RuntimeError):
    """Raised when the Phase 6 pipeline cannot complete a run."""


class SonarQubeOperationError(RuntimeError):
    """Raised when a SonarQube API operation returns failure."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sanitize(text: str | None) -> str | None:
    if text is None:
        return None

    return redact_secrets(str(text), env_secret_values())


class Phase6Pipeline:
    """Coordinate one controlled technical-debt remediation cycle."""

    def __init__(
        self,
        config: Phase6Config,
        *,
        sonarqube_client: Any | None = None,
        omega_runner: Any | None = None,
        tirion_runner: Any | None = None,
        scanner: Any | None = None,
        store: Any | None = None,
        test_runner: Any | None = None,
        prioritizer: IssuePrioritizer | None = None,
        context_retriever: ContextRetriever | None = None,
        omega_analyzer: OmegaAnalyzer | None = None,
        remediator: TirionRemediator | Any | None = None,
        verifier: SonarQubeVerifier | Any | None = None,
        validator: RemediationValidator | Any | None = None,
        backup_manager: BackupManager | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        shutdown_controller: ShutdownController | None = None,
        remediation_guard: RemediationGuard | None = None,
        logger: Any | None = None,
        deadline_factory: Callable[
            [float], ExecutionDeadline
        ] = ExecutionDeadline,
    ) -> None:
        self.config = config
        self.config.validate()
        self.retry_policy = retry_policy or RetryPolicy(
            max_attempts=config.retry_max_attempts,
            base_delay=config.retry_base_delay,
            max_delay=config.retry_max_delay,
            jitter=config.retry_jitter,
        )
        self.sleep_fn = sleep_fn
        self.shutdown_controller = (
            shutdown_controller or ShutdownController()
        )
        self.logger = logger or get_logger("nightcrew.pipeline")
        self.deadline_factory = deadline_factory

        self.sonarqube = sonarqube_client or SonarQubeClient(
            host_url=config.sonarqube_host,
            project_key=config.sonarqube_project_key,
            timeout=config.sonar_timeout,
        )
        self.prioritizer = prioritizer or IssuePrioritizer()
        self.context_retriever = context_retriever or ContextRetriever(
            config.target_repo,
            context_radius=config.context_radius,
            max_lines=config.max_context_lines,
            max_file_bytes=config.max_file_bytes,
        )

        self.omega_runner = omega_runner
        self.omega_analyzer = omega_analyzer

        if self.omega_analyzer is None:
            if self.omega_runner is None:
                self.omega_runner = OmegaRunner(
                    timeout=config.omega_timeout,
                    request_workspace=config.target_repo,
                )

            self.omega_analyzer = OmegaAnalyzer(
                self.omega_runner,
                target_repo=config.target_repo,
                repositories_root=OMEGA_DEFAULT_WORKSPACE,
            )

        self.scanner = scanner
        self.verifier = verifier
        self.test_runner = test_runner
        self.validator = validator

        if self.validator is None and not config.dry_run:
            if self.verifier is None:
                if self.scanner is None:
                    self.scanner = SonarScanner(
                        workspace=config.target_repo,
                        project_key=config.sonarqube_project_key,
                        host_url=config.sonarqube_host,
                        command=config.scanner_command,
                        timeout=config.sonar_scan_timeout,
                    )

                self.verifier = SonarQubeVerifier(
                    self.sonarqube,
                    self.scanner,
                    timeout=config.ce_wait_timeout,
                    poll_interval=config.ce_poll_interval,
                )

            if self.test_runner is None:
                self.test_runner = TestRunner(
                    config.target_repo,
                    timeout=config.test_timeout,
                )

            self.validator = RemediationValidator(
                self.test_runner,
                self.verifier,
            )

        self.remediator = remediator

        if self.remediator is None:
            if tirion_runner is None:
                tirion_runner = TirionRunner(
                    workspace=config.target_repo,
                    timeout=config.tirion_timeout,
                )

            self.remediator = TirionRemediator(
                tirion_runner,
                target_repo=config.target_repo,
                backup_manager=backup_manager,
                backup_root=config.backup_root,
                max_files=config.max_files_changed,
                max_diff_lines=config.max_diff_lines,
            )

        self.store = store or SQLiteExecutionStore(config.db_path)
        self.remediation_guard = remediation_guard or RemediationGuard(
            self.store,
            config.max_attempts_per_issue,
        )

    def _retry_sonar(self, operation: Callable[[], Any]) -> Any:
        return retry_call(
            operation,
            self.retry_policy,
            retry_on=(
                SonarQubeOperationError,
                TimeoutError,
                OSError,
            ),
            sleep_fn=self.sleep_fn,
            on_retry=self._log_retry,
        )

    @staticmethod
    def _require_sonar_success(
        result: Any,
        operation: str,
    ) -> Any:
        if not getattr(result, "success", False):
            raise SonarQubeOperationError(
                f"{operation} failed: "
                f"{getattr(result, 'error', None) or 'unknown error'}"
            )

        return result

    def _log_retry(
        self,
        attempt: int,
        delay: float,
        exc: BaseException,
    ) -> None:
        log_event(
            self.logger,
            "retry_scheduled",
            level="WARNING",
            attempt=attempt,
            delay_seconds=delay,
            error=build_error_report(exc).to_dict(),
        )

    def _audit(
        self,
        run_id: str | None,
        event_type: str,
        *,
        level: str = "info",
        message: str | None = None,
        issue_key: str | None = None,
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
                issue_key=issue_key,
                data=data or {},
            )
        except Exception:
            pass

    def run_once(
        self,
        issue_key: str | None = None,
        max_issues: int = 1,
    ) -> list[ExecutionRecord]:
        if max_issues <= 0:
            raise ValueError("max_issues must be greater than zero.")

        recover = getattr(self.store, "recover_interrupted_runs", None)

        if callable(recover):
            try:
                recovered = recover()

                if recovered:
                    log_event(
                        self.logger,
                        "interrupted_runs_recovered",
                        level="WARNING",
                        recovered_runs=recovered,
                    )
            except Exception:
                pass

        run_id = uuid.uuid4().hex
        started_at = _utc_now()
        self.store.create_run(
            run_id,
            project_key=self.config.sonarqube_project_key,
            target_repo=str(self.config.target_repo),
            started_at=started_at,
            metadata={
                "dry_run": self.config.dry_run,
                "max_issues": max_issues,
                "issue_key_filter": issue_key,
                "max_attempts_per_issue": (
                    self.config.max_attempts_per_issue
                ),
                "execution_time_limit_seconds": (
                    self.config.execution_time_limit_seconds
                ),
            },
        )
        self._audit(
            run_id,
            "run_started",
            data={
                "project_key": self.config.sonarqube_project_key,
                "target_repo": str(self.config.target_repo),
                "dry_run": self.config.dry_run,
                "max_issues": max_issues,
            },
        )
        log_event(
            self.logger,
            "run_started",
            run_id=run_id,
            project_key=self.config.sonarqube_project_key,
            target_repo=str(self.config.target_repo),
            dry_run=self.config.dry_run,
            max_issues=max_issues,
        )

        try:
            if self.shutdown_controller.is_requested:
                reason = self.shutdown_controller.reason
                self.store.record_checkpoint(
                    run_id,
                    "run_interrupted",
                    {"reason": reason},
                )
                self.store.finish_run(
                    run_id,
                    "interrupted",
                    finished_at=_utc_now(),
                )
                self._audit(
                    run_id,
                    "run_interrupted",
                    level="warning",
                    message=reason,
                    data={"reason": reason},
                )
                log_event(
                    self.logger,
                    "run_interrupted",
                    level="WARNING",
                    run_id=run_id,
                    reason=reason,
                )
                return []

            deadline = self.deadline_factory(
                self.config.execution_time_limit_seconds
            )
            deadline.check("SonarQube issue retrieval")

            issues_result = self._retry_sonar(
                lambda: self._require_sonar_success(
                    self.sonarqube.get_unresolved_issues(
                        page_size=100,
                        max_pages=50,
                    ),
                    "Issue retrieval",
                )
            )
            data = issues_result.data or {}
            raw_issues = data.get("issues", [])

            if not isinstance(raw_issues, list):
                raise PipelineError(
                    "Unexpected SonarQube issues response format."
                )

            issues: list[SonarIssue] = []

            for index, raw_issue in enumerate(raw_issues):
                try:
                    issues.append(SonarIssue.from_sonar(raw_issue))
                except ValueError as exc:
                    raise PipelineError(
                        "Invalid SonarQube issue at index "
                        f"{index}: {exc}"
                    ) from exc

            self._audit(
                run_id,
                "issues_retrieved",
                data={"total": len(issues)},
            )
            log_event(
                self.logger,
                "issues_retrieved",
                run_id=run_id,
                total=len(issues),
            )

            unresolved = self.prioritizer.filter_unresolved(issues)
            prioritized = self.prioritizer.prioritize(unresolved)

            if issue_key is not None:
                prioritized = [
                    item
                    for item in prioritized
                    if item.issue.key == issue_key
                ]

                if not prioritized:
                    raise PipelineError(
                        "Issue not found among unresolved issues: "
                        f"{issue_key}"
                    )

            selected = prioritized[:max_issues]

            if not selected:
                self.store.record_checkpoint(
                    run_id,
                    "run_finished",
                    {"status": "completed", "issues_processed": 0},
                )
                self.store.finish_run(
                    run_id,
                    "completed",
                    finished_at=_utc_now(),
                )
                self._audit(
                    run_id,
                    "run_finished",
                    data={
                        "status": "completed",
                        "issues_processed": 0,
                    },
                )
                log_event(
                    self.logger,
                    "run_finished",
                    run_id=run_id,
                    status="completed",
                    issues_processed=0,
                )
                return []

            baseline_quality_gate: str | None = None
            gate_result = None

            try:
                gate_result = self._retry_sonar(
                    lambda: self._require_sonar_success(
                        self.sonarqube.get_quality_gate(),
                        "Quality gate retrieval",
                    )
                )
            except RetryExhaustedError as exc:
                log_event(
                    self.logger,
                    "baseline_quality_gate_unavailable",
                    level="WARNING",
                    run_id=run_id,
                    error=build_error_report(exc).to_dict(),
                )

            if (
                gate_result is not None
                and gate_result.success
                and isinstance(gate_result.data, dict)
            ):
                status = gate_result.data.get("status")

                if status:
                    baseline_quality_gate = str(status).upper()

            records: list[ExecutionRecord] = []

            for item in selected:
                if self.shutdown_controller.is_requested:
                    reason = self.shutdown_controller.reason
                    self.store.record_checkpoint(
                        run_id,
                        "run_interrupted",
                        {
                            "reason": reason,
                            "issues_processed": len(records),
                        },
                    )
                    self.store.finish_run(
                        run_id,
                        "interrupted",
                        finished_at=_utc_now(),
                    )
                    self._audit(
                        run_id,
                        "run_interrupted",
                        level="warning",
                        message=reason,
                        data={
                            "reason": reason,
                            "issues_processed": len(records),
                        },
                    )
                    log_event(
                        self.logger,
                        "run_interrupted",
                        level="WARNING",
                        run_id=run_id,
                        reason=reason,
                        issues_processed=len(records),
                    )
                    return records

                if deadline.expired():
                    elapsed = deadline.elapsed()
                    self.store.record_checkpoint(
                        run_id,
                        "run_timed_out",
                        {
                            "elapsed_seconds": elapsed,
                            "issues_processed": len(records),
                        },
                    )
                    self.store.finish_run(
                        run_id,
                        "timed_out",
                        finished_at=_utc_now(),
                    )
                    self._audit(
                        run_id,
                        "run_timed_out",
                        level="warning",
                        data={
                            "elapsed_seconds": elapsed,
                            "issues_processed": len(records),
                        },
                    )
                    log_event(
                        self.logger,
                        "run_timed_out",
                        level="WARNING",
                        run_id=run_id,
                        elapsed_seconds=elapsed,
                        issues_processed=len(records),
                    )
                    return records

                fingerprint = issue_fingerprint(
                    self.config.sonarqube_project_key,
                    item.issue.key,
                    rule=item.issue.rule,
                    file_path=item.issue.relative_path,
                )
                eligibility = self.remediation_guard.check(
                    fingerprint
                )

                if not eligibility.allowed:
                    skipped_record = self._build_record(
                        run_id=run_id,
                        issue_key=item.issue.key,
                        outcome=Outcome.SKIPPED,
                        started_at=_utc_now(),
                        error=None,
                        recommendation=None,
                        change_summary=None,
                        test_results=[],
                        sonar_verification=None,
                        restored=False,
                        metadata={
                            "skip_reason": eligibility.reason,
                            "attempts_used": eligibility.attempts_used,
                            "fingerprint": fingerprint,
                        },
                    )
                    self.store.record_execution(
                        run_id,
                        skipped_record,
                    )
                    self.store.record_checkpoint(
                        run_id,
                        "issue_skipped",
                        {
                            "issue_key": item.issue.key,
                            "reason": eligibility.reason,
                            "attempts_used": eligibility.attempts_used,
                        },
                    )
                    self._audit(
                        run_id,
                        "issue_skipped",
                        message=eligibility.reason,
                        issue_key=item.issue.key,
                        data={
                            "reason": eligibility.reason,
                            "attempts_used": eligibility.attempts_used,
                        },
                    )
                    log_event(
                        self.logger,
                        "issue_skipped",
                        run_id=run_id,
                        issue_key=item.issue.key,
                        reason=eligibility.reason,
                        attempts_used=eligibility.attempts_used,
                    )
                    records.append(skipped_record)
                    continue

                log_event(
                    self.logger,
                    "issue_started",
                    run_id=run_id,
                    issue_key=item.issue.key,
                    severity=item.issue.severity,
                    priority_score=item.score,
                    fingerprint=fingerprint,
                )
                self._audit(
                    run_id,
                    "issue_started",
                    issue_key=item.issue.key,
                    data={
                        "severity": item.issue.severity,
                        "priority_score": item.score,
                        "fingerprint": fingerprint,
                    },
                )

                record = self._process_issue(
                    run_id,
                    item.issue,
                    baseline_quality_gate,
                )

                if record.outcome in {
                    Outcome.ACCEPTED,
                    Outcome.REJECTED,
                    Outcome.FAILED,
                }:
                    self.remediation_guard.record_attempt(
                        run_id=run_id,
                        issue_key=item.issue.key,
                        fingerprint=fingerprint,
                        attempt_number=eligibility.attempts_used + 1,
                        outcome=record.outcome.value,
                        started_at=record.started_at,
                        finished_at=record.finished_at,
                        error=record.error,
                    )

                self.store.record_checkpoint(
                    run_id,
                    "issue_processed",
                    {
                        "issue_key": item.issue.key,
                        "outcome": record.outcome.value,
                        "fingerprint": fingerprint,
                    },
                )
                self._audit(
                    run_id,
                    "issue_processed",
                    issue_key=item.issue.key,
                    data={
                        "outcome": record.outcome.value,
                        "restored": record.restored,
                    },
                )
                log_event(
                    self.logger,
                    "issue_processed",
                    run_id=run_id,
                    issue_key=item.issue.key,
                    outcome=record.outcome.value,
                    restored=record.restored,
                )
                records.append(record)

            run_status = (
                "completed"
                if all(
                    record.outcome != Outcome.FAILED
                    for record in records
                )
                else "completed_with_failures"
            )
            self.store.record_checkpoint(
                run_id,
                "run_finished",
                {
                    "status": run_status,
                    "issues_processed": len(records),
                },
            )
            self.store.finish_run(
                run_id,
                run_status,
                finished_at=_utc_now(),
            )
            self._audit(
                run_id,
                "run_finished",
                data={
                    "status": run_status,
                    "issues_processed": len(records),
                },
            )
            log_event(
                self.logger,
                "run_finished",
                run_id=run_id,
                status=run_status,
                issues_processed=len(records),
            )
            return records
        except ExecutionTimeLimitExceeded as exc:
            error = _sanitize(str(exc))

            try:
                self.store.record_checkpoint(
                    run_id,
                    "run_timed_out",
                    {"error": error},
                )
                self.store.finish_run(
                    run_id,
                    "timed_out",
                    finished_at=_utc_now(),
                )
            except Exception:
                pass

            self._audit(
                run_id,
                "run_timed_out",
                level="warning",
                message=error,
                data={"error": error},
            )
            log_event(
                self.logger,
                "run_timed_out",
                level="WARNING",
                run_id=run_id,
                error=build_error_report(exc).to_dict(),
            )
            return []
        except Exception as exc:
            report = build_error_report(exc)

            try:
                self.store.record_checkpoint(
                    run_id,
                    "run_failed",
                    {"error": report.to_dict()},
                )
                self.store.finish_run(
                    run_id,
                    "failed",
                    finished_at=_utc_now(),
                )
            except Exception:
                pass

            self._audit(
                run_id,
                "run_failed",
                level="error",
                message=report.message,
                data={"error": report.to_dict()},
            )
            log_event(
                self.logger,
                "run_failed",
                level="ERROR",
                run_id=run_id,
                error=report.to_dict(),
            )

            if isinstance(exc, PipelineError):
                raise

            raise PipelineError(
                _sanitize(str(exc)) or "Phase 6 pipeline failed."
            ) from exc

    def _process_issue(
        self,
        run_id: str,
        issue: SonarIssue,
        baseline_quality_gate: str | None,
    ) -> ExecutionRecord:
        started_at = _utc_now()
        recommendation: RemediationRecommendation | None = None
        attempt: RemediationAttempt | None = None
        outcome = Outcome.FAILED
        error: str | None = None
        restored = False
        change_summary: dict[str, Any] | None = None
        test_results: list[TestResult] = []
        sonar_verification: Any | None = None
        metadata: dict[str, Any] = {}

        try:
            context: SourceContext = (
                self.context_retriever.retrieve(issue)
            )
            metadata["context_file"] = context.file_path
            metadata["context_start_line"] = context.start_line
            metadata["context_end_line"] = context.end_line
            metadata["context_sha256"] = context.sha256
            log_event(
                self.logger,
                "context_retrieved",
                run_id=run_id,
                issue_key=issue.key,
                file=context.file_path,
                start_line=context.start_line,
                end_line=context.end_line,
            )

            recommendation = self.omega_analyzer.analyze(
                issue,
                context,
            )
            log_event(
                self.logger,
                "omega_analysis_completed",
                run_id=run_id,
                issue_key=issue.key,
                summary=recommendation.summary,
                risk_level=recommendation.risk_level,
                confidence=recommendation.confidence,
            )

            if self.config.dry_run:
                outcome = Outcome.DRY_RUN
                record = self._build_record(
                    run_id=run_id,
                    issue_key=issue.key,
                    outcome=outcome,
                    started_at=started_at,
                    error=None,
                    recommendation=recommendation,
                    change_summary=None,
                    test_results=[],
                    sonar_verification=None,
                    restored=False,
                    metadata=metadata,
                )
                self.store.record_execution(run_id, record)
                log_event(
                    self.logger,
                    "dry_run_completed",
                    run_id=run_id,
                    issue_key=issue.key,
                )
                return record

            attempt = self.remediator.execute(
                issue,
                recommendation,
                context,
            )
            change_summary = attempt.summary()
            restored = attempt.restored
            log_event(
                self.logger,
                "tirion_attempt_completed",
                run_id=run_id,
                issue_key=issue.key,
                change_control_ok=attempt.change_control_ok,
                changed_files=getattr(attempt, "changed_files", []),
                restored=attempt.restored,
                reason=getattr(attempt, "change_control_reason", None),
                runner_error=getattr(attempt, "runner_error", None),
            )

            if not attempt.change_control_ok:
                outcome = Outcome.REJECTED
                error = _sanitize(
                    attempt.change_control_reason
                    or attempt.runner_error
                    or "Change control rejected the remediation."
                )
            else:
                if self.validator is None:
                    raise PipelineError(
                        "Remediation validator is not configured."
                    )

                commands: list[list[str]] = [
                    list(self.config.test_command),
                    *[
                        list(command)
                        for command in self.config.validation_commands
                    ],
                ]
                validation = self.validator.validate(
                    issue.key,
                    commands,
                    baseline_quality_gate=baseline_quality_gate,
                )
                test_results = list(
                    validation.test_suite.results
                )
                sonar_verification = validation.sonar_verification
                log_event(
                    self.logger,
                    "validation_completed",
                    run_id=run_id,
                    issue_key=issue.key,
                    passed=validation.passed,
                    reasons=validation.reasons,
                )

                if validation.passed:
                    outcome = Outcome.ACCEPTED
                else:
                    outcome = Outcome.REJECTED
                    error = _sanitize(
                        "; ".join(validation.reasons)
                        or "Validation failed."
                    )
                    rollback = self.remediator.rollback(attempt)
                    restored = rollback.restored
                    log_event(
                        self.logger,
                        "rollback_completed",
                        run_id=run_id,
                        issue_key=issue.key,
                        restored=rollback.restored,
                        reason=rollback.reason,
                    )
                    self._audit(
                        run_id,
                        "rollback_completed",
                        issue_key=issue.key,
                        data={
                            "restored": rollback.restored,
                            "reason": rollback.reason,
                        },
                    )

                    if not rollback.restored:
                        error = (
                            f"{error} Rollback warning: "
                            f"{_sanitize(rollback.reason)}"
                        )

            record = self._build_record(
                run_id=run_id,
                issue_key=issue.key,
                outcome=outcome,
                started_at=started_at,
                error=error,
                recommendation=recommendation,
                change_summary=change_summary,
                test_results=test_results,
                sonar_verification=sonar_verification,
                restored=restored,
                metadata=metadata,
            )
            self.store.record_execution(run_id, record)
            return record
        except Exception as exc:
            error = _sanitize(str(exc)) or (
                "Phase 6 issue processing failed."
            )
            log_event(
                self.logger,
                "issue_processing_failed",
                level="ERROR",
                run_id=run_id,
                issue_key=issue.key,
                error=build_error_report(exc).to_dict(),
            )
            self._audit(
                run_id,
                "issue_processing_failed",
                level="error",
                message=error,
                issue_key=issue.key,
                data={"error": error},
            )

            if attempt is not None and attempt.change_control_ok:
                try:
                    rollback = self.remediator.rollback(attempt)
                    restored = rollback.restored

                    if not rollback.restored:
                        error = (
                            f"{error} Rollback warning: "
                            f"{_sanitize(rollback.reason)}"
                        )
                except Exception as rollback_exc:
                    error = (
                        f"{error} Rollback failed: "
                        f"{_sanitize(str(rollback_exc))}"
                    )
            elif attempt is not None:
                restored = attempt.restored

            if change_summary is None and attempt is not None:
                change_summary = attempt.summary()

            record = self._build_record(
                run_id=run_id,
                issue_key=issue.key,
                outcome=Outcome.FAILED,
                started_at=started_at,
                error=error,
                recommendation=recommendation,
                change_summary=change_summary,
                test_results=test_results,
                sonar_verification=sonar_verification,
                restored=restored,
                metadata=metadata,
            )
            self.store.record_execution(run_id, record)
            return record

    @staticmethod
    def _build_record(
        *,
        run_id: str,
        issue_key: str,
        outcome: Outcome,
        started_at: str,
        error: str | None,
        recommendation: RemediationRecommendation | None,
        change_summary: dict[str, Any] | None,
        test_results: list[TestResult],
        sonar_verification: Any | None,
        restored: bool,
        metadata: dict[str, Any],
    ) -> ExecutionRecord:
        return ExecutionRecord(
            run_id=run_id,
            issue_key=issue_key,
            outcome=outcome,
            started_at=started_at,
            finished_at=_utc_now(),
            error=error,
            recommendation=(
                recommendation.to_dict()
                if recommendation is not None
                else None
            ),
            change_summary=change_summary,
            test_results=test_results,
            sonar_verification=sonar_verification,
            restored=restored,
            metadata=metadata,
        )
