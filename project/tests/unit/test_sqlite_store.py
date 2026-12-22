import tempfile
import unittest
from pathlib import Path

from src.orchestrator.models import (
    ExecutionRecord,
    Outcome,
    TestResult,
)
from src.storage.sqlite_store import SQLiteExecutionStore


def make_record(
    run_id: str = "run-1",
    outcome: Outcome = Outcome.ACCEPTED,
    error: str | None = None,
) -> ExecutionRecord:
    return ExecutionRecord(
        run_id=run_id,
        issue_key="issue-1",
        outcome=outcome,
        started_at="2026-01-01T00:00:00+00:00",
        finished_at="2026-01-01T00:01:00+00:00",
        error=error,
        test_results=[
            TestResult(
                command=["pytest", "-q"],
                exit_code=0,
                passed=True,
                output="1 passed",
            )
        ],
    )


class TestSQLiteExecutionStore(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_directory.name) / "nightcrew.db"
        self.store = SQLiteExecutionStore(self.db_path)

    def tearDown(self):
        self.temp_directory.cleanup()

    def test_creates_database(self):
        self.assertTrue(self.db_path.is_file())

    def test_create_finish_and_get_run(self):
        self.store.create_run(
            "run-1",
            project_key="project",
            target_repo="/tmp/repo",
            metadata={"dry_run": False},
        )
        self.store.finish_run("run-1", "completed")

        run = self.store.get_run("run-1")

        self.assertIsNotNone(run)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["project_key"], "project")
        self.assertEqual(run["metadata"], {"dry_run": False})
        self.assertIsNotNone(run["finished_at"])

    def test_record_and_get_executions(self):
        self.store.create_run(
            "run-1",
            project_key="project",
            target_repo="/tmp/repo",
        )

        row_id = self.store.record_execution(
            "run-1",
            make_record(),
        )

        executions = self.store.get_executions("run-1")

        self.assertGreater(row_id, 0)
        self.assertEqual(len(executions), 1)
        self.assertEqual(executions[0]["issue_key"], "issue-1")
        self.assertEqual(executions[0]["outcome"], "accepted")
        self.assertEqual(
            executions[0]["record"]["test_results"][0]["passed"],
            True,
        )

    def test_execution_persists_across_store_instances(self):
        self.store.create_run(
            "run-1",
            project_key="project",
            target_repo="/tmp/repo",
        )
        self.store.record_execution(
            "run-1",
            make_record(outcome=Outcome.REJECTED, error="Tests failed."),
        )

        reopened = SQLiteExecutionStore(self.db_path)
        executions = reopened.get_executions("run-1")

        self.assertEqual(len(executions), 1)
        self.assertEqual(executions[0]["outcome"], "rejected")
        self.assertEqual(executions[0]["error"], "Tests failed.")

    def test_get_runs_returns_created_runs(self):
        self.store.create_run(
            "run-1",
            project_key="project",
            target_repo="/tmp/repo",
        )

        runs = self.store.get_runs()

        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["id"], "run-1")
        self.assertEqual(runs[0]["status"], "running")

    def test_finish_missing_run_raises(self):
        with self.assertRaises(KeyError):
            self.store.finish_run("missing", "completed")

    def test_record_for_missing_run_raises(self):
        with self.assertRaises(KeyError):
            self.store.record_execution(
                "missing",
                make_record(run_id="missing"),
            )

    def test_invalid_record_is_rejected(self):
        self.store.create_run(
            "run-1",
            project_key="project",
            target_repo="/tmp/repo",
        )

        with self.assertRaises(ValueError):
            self.store.record_execution("run-1", {})

        with self.assertRaises(TypeError):
            self.store.record_execution("run-1", "invalid")

    def test_dictionary_record_is_accepted(self):
        self.store.create_run(
            "run-1",
            project_key="project",
            target_repo="/tmp/repo",
        )

        row_id = self.store.record_execution(
            "run-1",
            {
                "issue_key": "issue-1",
                "outcome": "rejected",
                "started_at": "2026-01-01T00:00:00+00:00",
                "finished_at": "2026-01-01T00:01:00+00:00",
                "error": "Rejected",
            },
        )

        self.assertGreater(row_id, 0)


if __name__ == "__main__":
    unittest.main()
