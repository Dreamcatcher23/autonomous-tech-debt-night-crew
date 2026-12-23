import tempfile
import unittest
from pathlib import Path

from src.storage.sqlite_store import SQLiteExecutionStore


class TestSQLiteReliabilityTables(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_directory.name) / "nightcrew.db"
        self.store = SQLiteExecutionStore(self.db_path)
        self.store.create_run(
            "run-1",
            project_key="project",
            target_repo="/tmp/repo",
        )

    def tearDown(self):
        self.temp_directory.cleanup()

    def record_attempt(self, **overrides):
        values = {
            "run_id": "run-1",
            "issue_key": "issue-1",
            "fingerprint": "fingerprint-1",
            "attempt_number": 1,
            "outcome": "rejected",
            "started_at": "2026-01-01T00:00:00+00:00",
            "finished_at": "2026-01-01T00:01:00+00:00",
            "error": "Tests failed.",
        }
        values.update(overrides)
        return self.store.record_issue_attempt(**values)

    def test_issue_attempts_persist_and_count(self):
        self.record_attempt()
        self.record_attempt(
            attempt_number=2,
            outcome="failed",
        )

        attempts = self.store.get_issue_attempts("fingerprint-1")

        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0]["attempt_number"], 1)
        self.assertEqual(attempts[1]["outcome"], "failed")
        self.assertEqual(
            self.store.count_issue_attempts("fingerprint-1"),
            2,
        )
        self.assertEqual(
            self.store.count_issue_attempts(
                "fingerprint-1",
                outcomes={"rejected"},
            ),
            1,
        )
        self.assertFalse(
            self.store.has_successful_attempt("fingerprint-1")
        )

        self.record_attempt(
            attempt_number=3,
            outcome="accepted",
        )

        self.assertTrue(
            self.store.has_successful_attempt("fingerprint-1")
        )

    def test_issue_attempt_validation(self):
        with self.assertRaises(ValueError):
            self.record_attempt(issue_key=" ")

        with self.assertRaises(ValueError):
            self.record_attempt(fingerprint=" ")

        with self.assertRaises(ValueError):
            self.record_attempt(attempt_number=0)

        with self.assertRaises(ValueError):
            self.record_attempt(outcome="")

        with self.assertRaises(ValueError):
            self.record_attempt(started_at="")

        with self.assertRaises(KeyError):
            self.record_attempt(run_id="missing")

    def test_checkpoints_are_ordered_and_latest_is_returned(self):
        self.store.record_checkpoint(
            "run-1",
            "run_started",
            {"max_issues": 1},
        )
        self.store.record_checkpoint(
            "run-1",
            "issue_processed",
            {"issue_key": "issue-1"},
        )

        checkpoints = self.store.get_checkpoints("run-1")
        latest = self.store.get_latest_checkpoint("run-1")

        self.assertEqual(len(checkpoints), 2)
        self.assertEqual(checkpoints[0]["state"], "run_started")
        self.assertEqual(checkpoints[1]["state"], "issue_processed")
        self.assertEqual(latest["state"], "issue_processed")
        self.assertEqual(
            latest["data"],
            {"issue_key": "issue-1"},
        )
        self.assertIsNone(
            self.store.get_latest_checkpoint("missing-run")
        )

    def test_checkpoint_validation(self):
        with self.assertRaises(ValueError):
            self.store.record_checkpoint("run-1", " ")

        with self.assertRaises(KeyError):
            self.store.record_checkpoint("missing", "run_started")

    def test_events_are_persisted_and_filtered(self):
        self.store.record_event(
            "run-1",
            "issue_processed",
            level="INFO",
            message="done",
            issue_key="issue-1",
            data={"outcome": "accepted"},
        )
        self.store.record_event(
            None,
            "global_event",
            level="WARNING",
            message="notice",
        )

        run_events = self.store.get_events("run-1")
        all_events = self.store.get_events()

        self.assertEqual(len(run_events), 1)
        self.assertEqual(run_events[0]["event_type"], "issue_processed")
        self.assertEqual(run_events[0]["level"], "info")
        self.assertEqual(run_events[0]["data"], {"outcome": "accepted"})
        self.assertEqual(len(all_events), 2)

    def test_event_validation(self):
        with self.assertRaises(ValueError):
            self.store.record_event("run-1", " ")

        with self.assertRaises(KeyError):
            self.store.record_event("missing", "run_failed")

    def test_create_run_custom_status_and_recover_selected_statuses(self):
        self.store.create_run(
            "monitoring-run",
            project_key="project",
            target_repo="/tmp/repo",
            status="monitoring",
        )

        self.assertEqual(
            self.store.get_run("monitoring-run")["status"],
            "monitoring",
        )

        recovered = self.store.recover_interrupted_runs(
            "monitoring crash",
            statuses=("monitoring",),
        )

        self.assertEqual(recovered, 1)
        self.assertEqual(
            self.store.get_run("monitoring-run")["status"],
            "interrupted",
        )
        self.assertEqual(
            self.store.get_run("run-1")["status"],
            "running",
        )

    def test_recover_interrupted_runs(self):
        self.store.create_run(
            "run-2",
            project_key="project",
            target_repo="/tmp/repo",
        )
        self.store.finish_run("run-2", "completed")

        recovered = self.store.recover_interrupted_runs(
            "process crashed"
        )

        self.assertEqual(recovered, 1)
        run_1 = self.store.get_run("run-1")
        run_2 = self.store.get_run("run-2")
        self.assertEqual(run_1["status"], "interrupted")
        self.assertIsNotNone(run_1["finished_at"])
        self.assertEqual(run_2["status"], "completed")
        events = self.store.get_events("run-1")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "run_recovered")
        self.assertEqual(
            events[0]["data"]["reason"],
            "process crashed",
        )
        self.assertEqual(self.store.recover_interrupted_runs(), 0)


if __name__ == "__main__":
    unittest.main()
