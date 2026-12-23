from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.monitoring import AutonomousRunner
from src.orchestrator.config import PipelineConfig
from src.orchestrator.pipeline import RemediationPipeline
from src.reliability.health import (
    HealthChecker,
    build_default_health_checks,
)
from src.reliability.logging import configure_logging
from src.reliability.retry import RetryPolicy
from src.reliability.shutdown import ShutdownController
from src.utils.redaction import env_secret_values, redact_secrets


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run one technical-debt remediation cycle or a "
            "controlled autonomous monitoring session."
        )
    )
    parser.add_argument(
        "--issue-key",
        default=None,
        help="Only process this SonarQube issue key.",
    )
    parser.add_argument(
        "--target-repo",
        default=None,
        help="Path to the approved target repository.",
    )
    parser.add_argument(
        "--project-key",
        default=None,
        help="SonarQube project key.",
    )
    parser.add_argument(
        "--sonar-host",
        default=None,
        help="SonarQube host URL.",
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="SQLite execution history path.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Analyze and produce a recommendation without invoking "
            "Tirion."
        ),
    )
    parser.add_argument(
        "--max-issues",
        type=int,
        default=1,
        help=(
            "Maximum number of issues to process in this cycle."
        ),
    )
    parser.add_argument(
        "--health-check",
        action="store_true",
        help=(
            "Run health checks for Tirion, Omega, SonarQube, "
            "and Docker, then exit."
        ),
    )
    parser.add_argument(
        "--autonomous",
        action="store_true",
        help=(
            "Run continuous autonomous monitoring mode. The "
            "default duration is 21600 seconds (six hours)."
        ),
    )
    parser.add_argument(
        "--short-mode",
        action="store_true",
        help=(
            "Run one short autonomous verification cycle with "
            "safe defaults (implies --autonomous)."
        ),
    )
    parser.add_argument(
        "--duration-seconds",
        type=float,
        default=None,
        help=(
            "Autonomous run duration in seconds. Defaults to "
            "21600 seconds, or 60 seconds in short mode."
        ),
    )
    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=None,
        help=(
            "Polling interval in seconds. Defaults to 300 "
            "seconds, or 5 seconds in short mode."
        ),
    )
    parser.add_argument(
        "--progress-seconds",
        type=float,
        default=None,
        help=(
            "Progress report interval in seconds. Defaults to "
            "60 seconds, or 10 seconds in short mode."
        ),
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=None,
        help=(
            "Maximum autonomous cycles before stopping. "
            "Short mode defaults to 1."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        if args.max_issues <= 0:
            raise ValueError(
                "--max-issues must be greater than zero."
            )

        config = PipelineConfig.from_env()

        if args.target_repo is not None:
            config.target_repo = Path(args.target_repo)

        if args.project_key is not None:
            config.sonarqube_project_key = args.project_key

        if args.sonar_host is not None:
            config.sonarqube_host = args.sonar_host

        if args.db_path is not None:
            config.db_path = Path(args.db_path)

        if args.dry_run:
            config.dry_run = True

        autonomous_requested = bool(
            args.autonomous or args.short_mode
        )
        autonomous_option_used = any(
            value is not None
            for value in (
                args.duration_seconds,
                args.poll_seconds,
                args.progress_seconds,
                args.max_cycles,
            )
        )

        if not autonomous_requested and autonomous_option_used:
            raise ValueError(
                "Autonomous options require --autonomous or "
                "--short-mode."
            )

        if args.health_check:
            checker = HealthChecker(
                build_default_health_checks(config)
            )
            statuses = checker.run_all()
            payload = {
                "healthy": all(
                    status.healthy for status in statuses
                ),
                "checks": [
                    status.to_dict() for status in statuses
                ],
            }
            output = redact_secrets(
                json.dumps(
                    payload,
                    indent=2,
                    ensure_ascii=False,
                ),
                env_secret_values(),
            )
            print(output)
            return 0 if payload["healthy"] else 1

        config.validate()
        configure_logging(config.log_level)
        shutdown_controller = ShutdownController()

        if autonomous_requested:
            duration_seconds = (
                args.duration_seconds
                if args.duration_seconds is not None
                else (
                    60.0
                    if args.short_mode
                    else config.autonomous_duration_seconds
                )
            )
            poll_interval_seconds = (
                args.poll_seconds
                if args.poll_seconds is not None
                else (
                    5.0
                    if args.short_mode
                    else config.poll_interval_seconds
                )
            )
            progress_interval_seconds = (
                args.progress_seconds
                if args.progress_seconds is not None
                else (
                    10.0
                    if args.short_mode
                    else config.progress_interval_seconds
                )
            )
            max_cycles = (
                args.max_cycles
                if args.max_cycles is not None
                else (
                    1
                    if args.short_mode
                    else config.autonomous_max_cycles
                )
            )

            def report_progress(report: dict) -> None:
                line = redact_secrets(
                    json.dumps(report, ensure_ascii=False),
                    env_secret_values(),
                )
                print(line, file=sys.stderr, flush=True)

            with shutdown_controller.install_signal_handlers():
                pipeline = RemediationPipeline(
                    config,
                    shutdown_controller=shutdown_controller,
                )
                runner = AutonomousRunner(
                    pipeline,
                    pipeline.store,
                    duration_seconds=duration_seconds,
                    poll_interval_seconds=poll_interval_seconds,
                    progress_interval_seconds=(
                        progress_interval_seconds
                    ),
                    max_cycles=max_cycles,
                    max_issues_per_cycle=args.max_issues,
                    short_mode=args.short_mode,
                    shutdown_controller=shutdown_controller,
                    sleep_fn=shutdown_controller.wait,
                    progress_callback=report_progress,
                    retry_policy=RetryPolicy(
                        max_attempts=config.retry_max_attempts,
                        base_delay=config.retry_base_delay,
                        max_delay=config.retry_max_delay,
                        jitter=config.retry_jitter,
                    ),
                )
                result = runner.run()

            payload = {"autonomous_run": result.to_dict()}
            output = redact_secrets(
                json.dumps(payload, indent=2, ensure_ascii=False),
                env_secret_values(),
            )
            print(output)
            return 0 if result.status == "completed" else 1

        with shutdown_controller.install_signal_handlers():
            pipeline = RemediationPipeline(
                config,
                shutdown_controller=shutdown_controller,
            )
            records = pipeline.run_once(
                issue_key=args.issue_key,
                max_issues=args.max_issues,
            )
        payload = {
            "run_records": [record.to_dict() for record in records]
        }
        output = redact_secrets(
            json.dumps(payload, indent=2, ensure_ascii=False),
            env_secret_values(),
        )
        print(output)
        return 0
    except Exception as exc:
        error = redact_secrets(
            str(exc),
            env_secret_values(),
        )
        print(
            json.dumps(
                {"error": error},
                indent=2,
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1
