import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from src.monitoring.autonomous_runner import AutonomousRunner
from src.orchestrator.models import ExecutionRecord, Outcome
from src.reliability.retry import RetryPolicy
from src.reliability.shutdown import ShutdownController
from src.storage.sqlite_store import SQLiteExecutionStore


class FakeClock:

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakePipeline:

    def __init__(self, results: list):
        self.results = list(results)
        self.calls: list[dict] = []

    def run_once(self, issue_key=None, max_issues=1):
        self.calls.append(
            {"issue_key": issue_key, "max_issues": max_issues}
        )

        if not self.results:
            return []

        item = self.results[0]

        if len(self.results) > 1:
            item = self.results.pop(0)

        if isinstance(item, Exception):
            raise item

        return item


def make_record(
    outcome: Outcome = Outcome.ACCEPTED,
    issue_key: str = "issue-1",
) -> ExecutionRecord:
    return ExecutionRecord(
        run_id="pipeline-run",
        issue_key=issue_key,
        outcome=outcome,
        started_at="2026-01-01T00:00:00+00:00",
        finished_at="2026-01-01T00:01:00+00:00",
    )


class TestAutonomousRunner(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_directory.name)
        self.store = SQLiteExecutionStore(self.base / "nightcrew.db")

    def tearDown(self):
        self.temp_directory.cleanup()

    def make_runner(
        self,
        pipeline: FakePipeline,
        *,
        duration_seconds: float = 100.0,
        poll_interval_seconds: float = 10.0,
        progress_interval_seconds: float = 20.0,
        max_cycles: int | None = 2,
        max_issues_per_cycle: int = 1,
        short_mode: bool = False,
        retry_policy: RetryPolicy | None = None,
        sleep_fn=None,
        shutdown: ShutdownController | None = None,
    ):
        clock = FakeClock()
        delays: list[float] = []
        progress: list[dict] = []
        controller = shutdown or ShutdownController()

        def default_sleep(seconds: float) -> None:
            delays.append(seconds)
            clock.advance(seconds)

        active_sleep = sleep_fn or default_sleep
        runner = AutonomousRunner(
            pipeline,
            self.store,
            duration_seconds=duration_seconds,
            poll_interval_seconds=poll_interval_seconds,
            progress_interval_seconds=progress_interval_seconds,
            max_cycles=max_cycles,
            max_issues_per_cycle=max_issues_per_cycle,
            short_mode=short_mode,
            shutdown_controller=controller,
            clock=clock,
            sleep_fn=active_sleep,
            progress_callback=progress.append,
            logger=Mock(),
            retry_policy=retry_policy
            or RetryPolicy(
                max_attempts=3,
                base_delay=1.0,
                max_delay=10.0,
                jitter=0.0,
            ),
            project_key="project",
            target_repo="/tmp/repo",
        )
        return runner, clock, delays, progress, controller

    def test_max_cycles_stops_cleanly_and_persists_state(self):
        pipeline = FakePipeline(
            [[make_record()], [make_record()]]
        )
        runner, _, delays, _, _ = self.make_runner(
            pipeline,
            max_cycles=2,
        )

        result = runner.run()

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.stop_reason, "max_cycles_reached")
        self.assertEqual(result.cycles, 2)
        self.assertEqual(result.accepted, 2)
        self.assertEqual(result.failed_cycles, 0)
        self.assertEqual(delays, [10.0])
        self.assertEqual(result.elapsed_seconds, 10.0)
        self.assertEqual(result.mode, "autonomous")
        run = self.store.get_run(result.run_id)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["metadata"]["mode"], "autonomous")
        self.assertFalse(run["metadata"]["short_mode"])
        checkpoints = self.store.get_checkpoints(result.run_id)
        states = [checkpoint["state"] for checkpoint in checkpoints]
        self.assertIn("autonomous_started", states)
        self.assertIn("cycle_started", states)
        self.assertIn("cycle_completed", states)
        self.assertIn("autonomous_finished", states)
        event_types = [
            event["event_type"]
            for event in self.store.get_events(result.run_id)
        ]
        self.assertIn("autonomous_started", event_types)
        self.assertIn("cycle_completed", event_types)
        self.assertIn("autonomous_finished", event_types)

    def test_duration_expiry_stops_cleanly(self):
        pipeline = FakePipeline([[make_record()]])
        runner, _, delays, _, _ = self.make_runner(
            pipeline,
            duration_seconds=25.0,
            poll_interval_seconds=10.0,
            max_cycles=None,
        )

        result = runner.run()

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.stop_reason, "duration_expired")
        self.assertEqual(result.cycles, 3)
        self.assertEqual(result.accepted, 3)
        self.assertEqual(delays, [10.0, 10.0, 5.0])
        self.assertEqual(result.elapsed_seconds, 25.0)

    def test_no_issues_records_noop_and_continues_monitoring(self):
        pipeline = FakePipeline([[], [], [make_record()]])
        runner, _, _, _, _ = self.make_runner(
            pipeline,
            max_cycles=3,
        )

        result = runner.run()

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.stop_reason, "max_cycles_reached")
        self.assertEqual(result.cycles, 3)
        self.assertEqual(result.no_op_cycles, 2)
        self.assertEqual(result.accepted, 1)
        self.assertEqual(result.last_issue_key, "issue-1")
        events = self.store.get_events(result.run_id)
        noop_events = [
            event
            for event in events
            if event["event_type"] == "no_remediation_required"
        ]
        self.assertEqual(len(noop_events), 2)
        completed = [
            checkpoint
            for checkpoint in self.store.get_checkpoints(
                result.run_id
            )
            if checkpoint["state"] == "cycle_completed"
        ]
        self.assertTrue(completed[0]["data"]["no_remediation_required"])
        self.assertFalse(completed[2]["data"]["no_remediation_required"])

    def test_all_skipped_records_count_as_noop(self):
        pipeline = FakePipeline(
            [
                [make_record(Outcome.SKIPPED)],
                [make_record(Outcome.SKIPPED)],
            ]
        )
        runner, _, _, _, _ = self.make_runner(
            pipeline,
            max_cycles=2,
        )

        result = runner.run()

        self.assertEqual(result.no_op_cycles, 2)
        self.assertEqual(result.skipped, 2)
        self.assertEqual(result.status, "completed")

    def test_transient_failure_recovers_with_backoff(self):
        pipeline = FakePipeline(
            [RuntimeError("temporary failure"), [make_record()]]
        )
        runner, _, delays, _, _ = self.make_runner(
            pipeline,
            max_cycles=2,
        )

        result = runner.run()

        self.assertEqual(result.status, "completed_with_failures")
        self.assertEqual(result.stop_reason, "max_cycles_reached")
        self.assertEqual(result.cycles, 2)
        self.assertEqual(result.failed_cycles, 1)
        self.assertEqual(result.accepted, 1)
        self.assertEqual(delays, [1.0])
        event_types = [
            event["event_type"]
            for event in self.store.get_events(result.run_id)
        ]
        self.assertIn("cycle_failed", event_types)
        self.assertIn("cycle_completed", event_types)

    def test_exponential_backoff_is_capped_and_clamped_to_remaining(self):
        pipeline = FakePipeline([RuntimeError("persistent")])
        runner, _, delays, _, _ = self.make_runner(
            pipeline,
            duration_seconds=20.0,
            poll_interval_seconds=5.0,
            max_cycles=None,
            retry_policy=RetryPolicy(
                max_attempts=3,
                base_delay=2.0,
                max_delay=8.0,
                jitter=0.0,
            ),
        )

        result = runner.run()

        self.assertEqual(result.status, "completed_with_failures")
        self.assertEqual(result.stop_reason, "duration_expired")
        self.assertEqual(result.cycles, 4)
        self.assertEqual(result.failed_cycles, 4)
        self.assertEqual(delays, [2.0, 4.0, 8.0, 6.0])
        self.assertEqual(result.elapsed_seconds, 20.0)

    def test_shutdown_before_run_interrupts(self):
        pipeline = FakePipeline([[make_record()]])
        shutdown = ShutdownController()
        shutdown.request_shutdown("test stop")
        runner, _, _, _, _ = self.make_runner(
            pipeline,
            shutdown=shutdown,
        )

        result = runner.run()

        self.assertEqual(result.status, "interrupted")
        self.assertEqual(result.stop_reason, "shutdown_requested")
        self.assertEqual(result.cycles, 0)
        self.assertEqual(pipeline.calls, [])
        self.assertEqual(
            self.store.get_run(result.run_id)["status"],
            "interrupted",
        )

    def test_shutdown_during_sleep_interrupts(self):
        pipeline = FakePipeline([[make_record()]])
        shutdown = ShutdownController()
        clock = FakeClock()
        delays: list[float] = []

        def sleep(seconds: float) -> None:
            delays.append(seconds)
            clock.advance(seconds)
            shutdown.request_shutdown("stop during sleep")

        runner, _, _, _, _ = self.make_runner(
            pipeline,
            max_cycles=None,
            shutdown=shutdown,
            sleep_fn=sleep,
        )

        result = runner.run()

        self.assertEqual(result.status, "interrupted")
        self.assertEqual(result.stop_reason, "shutdown_requested")
        self.assertEqual(result.cycles, 1)
        self.assertEqual(delays, [10.0])

    def test_progress_reporting_interval_and_final_report(self):
        pipeline = FakePipeline([[make_record()]])
        runner, _, _, progress, _ = self.make_runner(
            pipeline,
            max_cycles=4,
            poll_interval_seconds=10.0,
            progress_interval_seconds=20.0,
        )

        result = runner.run()

        self.assertEqual(result.progress_reports, 3)
        self.assertEqual(len(progress), 3)
        self.assertEqual(progress[0]["elapsed_seconds"], 0.0)
        self.assertEqual(progress[1]["elapsed_seconds"], 20.0)
        self.assertEqual(progress[-1]["status"], "completed")
        self.assertEqual(
            progress[-1]["stop_reason"],
            "max_cycles_reached",
        )

    def test_short_mode_metadata_and_single_cycle(self):
        pipeline = FakePipeline([[make_record()]])
        runner, _, _, _, _ = self.make_runner(
            pipeline,
            duration_seconds=60.0,
            poll_interval_seconds=5.0,
            max_cycles=1,
            short_mode=True,
        )

        result = runner.run()

        self.assertEqual(result.mode, "short")
        self.assertEqual(result.cycles, 1)
        self.assertEqual(result.stop_reason, "max_cycles_reached")
        self.assertEqual(
            self.store.get_run(result.run_id)["metadata"]["short_mode"],
            True,
        )

    def test_pipeline_called_with_configured_max_issues(self):
        pipeline = FakePipeline([[make_record()]])
        runner, _, _, _, _ = self.make_runner(
            pipeline,
            max_cycles=1,
            max_issues_per_cycle=3,
        )

        runner.run()

        self.assertEqual(pipeline.calls[0]["max_issues"], 3)

    def test_interrupted_monitoring_run_recovered_at_start(self):
        self.store.create_run(
            "stale-monitoring",
            project_key="project",
            target_repo="/tmp/repo",
            status="monitoring",
        )
        pipeline = FakePipeline([[make_record()]])
        runner, _, _, _, _ = self.make_runner(
            pipeline,
            max_cycles=1,
        )

        runner.run()

        stale = self.store.get_run("stale-monitoring")
        self.assertEqual(stale["status"], "interrupted")
        events = self.store.get_events("stale-monitoring")
        self.assertEqual(events[0]["event_type"], "run_recovered")
        self.assertEqual(
            events[0]["data"]["previous_status"],
            "monitoring",
        )

    def test_result_serialization(self):
        pipeline = FakePipeline([[make_record()]])
        runner, _, _, _, _ = self.make_runner(
            pipeline,
            max_cycles=1,
        )

        result = runner.run()
        payload = result.to_dict()

        self.assertEqual(payload["mode"], "autonomous")
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["cycles"], 1)
        self.assertIn("metadata", payload)

    def test_invalid_constructor_arguments(self):
        pipeline = FakePipeline([[make_record()]])

        with self.assertRaises(ValueError):
            AutonomousRunner(object(), self.store)

        with self.assertRaises(ValueError):
            AutonomousRunner(pipeline, object())

        for overrides in (
            {"duration_seconds": 0},
            {"poll_interval_seconds": 0},
            {"progress_interval_seconds": 0},
            {"max_cycles": 0},
            {"max_issues_per_cycle": 0},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    runner, _, _, _, _ = self.make_runner(
                        pipeline,
                        **overrides,
                    )


if __name__ == "__main__":
    unittest.main()
