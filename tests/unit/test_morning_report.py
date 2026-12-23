import tempfile
import unittest
from pathlib import Path

from src.reporting.morning_report import build_morning_report
from src.storage.sqlite_store import SQLiteExecutionStore

SINCE = "2026-12-23T00:00:00+00:00"
UNTIL = "2026-12-24T00:00:00+00:00"


def record(run_id, outcome, started, **extra):
    base = {
        "run_id": run_id,
        "issue_key": "secret-issue-key-123",
        "outcome": outcome,
        "started_at": started,
        "finished_at": started,
        "error": None,
        "recommendation": None,
        "change_summary": None,
        "test_results": [],
        "sonar_verification": None,
        "restored": False,
        "metadata": {},
    }
    base.update(extra)
    return base


class TestMorningReport(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "history.db"
        self.store = SQLiteExecutionStore(self.db)
        self.addCleanup(self.store.close)
        for run_id in ("r1", "r2"):
            self.store.create_run(
                run_id,
                project_key="p",
                target_repo="/private/local/path",
                started_at="2026-12-23T10:00:00+00:00",
            )

    def test_reports_fix_failure_and_attention(self):
        self.store.record_execution("r1", record(
            "r1", "accepted", "2026-12-23T10:00:00+00:00",
            recommendation={"summary": "Remove TODOs", "risk_level": "low",
                            "confidence": 0.94},
            change_summary={"changed_files": ["a.py"], "diff_line_count": 6,
                            "change_control_ok": True},
            sonar_verification={"issue_status": "CLOSED",
                                "baseline_quality_gate": "ERROR",
                                "quality_gate_status": "OK"},
        ))
        self.store.record_execution("r2", record(
            "r2", "failed", "2026-12-23T11:00:00+00:00",
            error="FIREWORKS_API_KEY environment variable is missing.",
        ))
        self.store.record_event(
            "r2", "autonomous_started",
            data={"duration_seconds": 21600},
            created_at="2026-12-23T09:00:00+00:00",
        )
        self.store.record_event(
            "r2", "autonomous_finished",
            data={"status": "interrupted", "stop_reason": "shutdown_requested",
                  "cycles": 3},
            created_at="2026-12-23T10:30:00+00:00",
        )

        report = build_morning_report(self.db, since=SINCE, until=UNTIL)

        self.assertIn("1 fix accepted, but 1 attempt(s) failed", report)
        self.assertIn("Remove TODOs", report)
        self.assertIn("a.py", report)
        self.assertIn("CLOSED", report)
        self.assertIn("FIREWORKS_API_KEY environment variable is missing", report)
        self.assertIn("stopped early (`shutdown_requested`", report)
        self.assertIn("1h 30m 00s of a configured 21600 s", report)

    def test_omits_identifiers_and_paths(self):
        self.store.record_execution("r1", record(
            "r1", "failed", "2026-12-23T10:00:00+00:00", error="boom"))

        report = build_morning_report(self.db, since=SINCE, until=UNTIL)

        self.assertNotIn("secret-issue-key-123", report)
        self.assertNotIn("/private/local/path", report)

    def test_empty_window_is_honest(self):
        report = build_morning_report(
            self.db,
            since="2026-01-01T00:00:00+00:00",
            until="2026-01-02T00:00:00+00:00",
        )

        self.assertIn("No remediation was attempted", report)
        self.assertIn("Nothing flagged.", report)

    def test_rejects_inverted_window(self):
        with self.assertRaises(ValueError):
            build_morning_report(self.db, since=UNTIL, until=SINCE)

    def test_missing_database_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            build_morning_report(
                self.db.with_name("nope.db"), since=SINCE, until=UNTIL)

    def test_does_not_modify_the_database(self):
        before = self.db.read_bytes()
        build_morning_report(self.db, since=SINCE, until=UNTIL)
        self.assertEqual(self.db.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
