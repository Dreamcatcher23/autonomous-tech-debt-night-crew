import unittest
from unittest.mock import Mock, patch

from src.integrations.sonarqube import SonarQubeClient


class TestSonarQubeIssueExtensions(unittest.TestCase):

    def setUp(self):
        self.client = SonarQubeClient(token="test-token")

    def test_get_issues_passes_resolved_filter(self):
        with patch.object(
            self.client,
            "_get",
            return_value={"issues": [], "total": 0, "paging": {}},
        ) as mock_get:
            result = self.client.get_issues(
                issue_types=["BUG"],
                resolved=False,
            )

        self.assertTrue(result.success)
        params = mock_get.call_args.args[1]
        self.assertEqual(params["resolved"], "false")
        self.assertEqual(params["types"], "BUG")

    def test_get_unresolved_issues_paginates(self):
        pages = [
            {
                "issues": [{"key": "issue-1"}, {"key": "issue-2"}],
                "total": 3,
                "paging": {},
            },
            {
                "issues": [{"key": "issue-3"}],
                "total": 3,
                "paging": {},
            },
        ]

        with patch.object(
            self.client,
            "_get",
            side_effect=pages,
        ) as mock_get:
            result = self.client.get_unresolved_issues(
                page_size=2,
                max_pages=5,
            )

        self.assertTrue(result.success)
        self.assertEqual(len(result.data["issues"]), 3)
        self.assertEqual(result.data["total"], 3)
        self.assertEqual(result.data["pages_fetched"], 2)

        first_params = mock_get.call_args_list[0].args[1]
        second_params = mock_get.call_args_list[1].args[1]

        self.assertEqual(first_params["p"], 1)
        self.assertEqual(first_params["resolved"], "false")
        self.assertEqual(second_params["p"], 2)
        self.assertEqual(second_params["resolved"], "false")

    def test_get_unresolved_issues_rejects_excessive_pages(self):
        with patch.object(
            self.client,
            "_get",
            return_value={
                "issues": [{"key": "issue-1"}],
                "total": 5,
                "paging": {},
            },
        ):
            result = self.client.get_unresolved_issues(
                page_size=1,
                max_pages=1,
            )

        self.assertFalse(result.success)
        self.assertIn("maximum page limit", result.error)

    def test_get_unresolved_issues_propagates_api_error(self):
        with patch.object(
            self.client,
            "_get",
            side_effect=RuntimeError("API unavailable"),
        ):
            result = self.client.get_unresolved_issues()

        self.assertFalse(result.success)
        self.assertIn("API unavailable", result.error)

    def test_get_issue_found(self):
        with patch.object(
            self.client,
            "_get",
            return_value={"issues": [{"key": "issue-1", "status": "OPEN"}]},
        ) as mock_get:
            result = self.client.get_issue("issue-1")

        self.assertTrue(result.success)
        self.assertTrue(result.data["found"])
        self.assertEqual(result.data["issue"]["key"], "issue-1")
        self.assertEqual(mock_get.call_args.args[1], {"issues": "issue-1"})

    def test_get_issue_not_found(self):
        with patch.object(
            self.client,
            "_get",
            return_value={"issues": []},
        ):
            result = self.client.get_issue("missing-issue")

        self.assertTrue(result.success)
        self.assertFalse(result.data["found"])
        self.assertIsNone(result.data["issue"])

    def test_get_issue_rejects_empty_key(self):
        result = self.client.get_issue("   ")

        self.assertFalse(result.success)
        self.assertIn("cannot be empty", result.error)

    def test_get_issue_rejects_unexpected_format(self):
        with patch.object(
            self.client,
            "_get",
            return_value={"issues": "not-a-list"},
        ):
            result = self.client.get_issue("issue-1")

        self.assertFalse(result.success)
        self.assertIn("response format", result.error)


class TestSonarQubeComputeEngineExtensions(unittest.TestCase):

    def setUp(self):
        self.client = SonarQubeClient(token="test-token")

    def test_get_ce_task_success(self):
        with patch.object(
            self.client,
            "_get",
            return_value={"task": {"id": "task-1", "status": "SUCCESS"}},
        ):
            result = self.client.get_ce_task("task-1")

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "SUCCESS")

    def test_get_ce_task_rejects_invalid_response(self):
        with patch.object(
            self.client,
            "_get",
            return_value={"task": "invalid"},
        ):
            result = self.client.get_ce_task("task-1")

        self.assertFalse(result.success)
        self.assertIn("response format", result.error)

    @patch("src.integrations.sonarqube.time.sleep")
    def test_wait_for_ce_task_polls_until_success(self, mock_sleep):
        with (
            patch.object(
                self.client,
                "_get",
                side_effect=[
                    {"task": {"id": "task-1", "status": "PENDING"}},
                    {"task": {"id": "task-1", "status": "SUCCESS"}},
                ],
            ),
            patch(
                "src.integrations.sonarqube.time.monotonic",
                return_value=0,
            ),
        ):
            result = self.client.wait_for_ce_task(
                "task-1",
                timeout=10,
                poll_interval=1.5,
            )

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "SUCCESS")
        mock_sleep.assert_called_once_with(1.5)

    def test_wait_for_ce_task_returns_failed_status(self):
        with patch.object(
            self.client,
            "_get",
            return_value={"task": {"id": "task-1", "status": "FAILED"}},
        ):
            result = self.client.wait_for_ce_task("task-1")

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "FAILED")

    def test_wait_for_ce_task_times_out(self):
        with (
            patch.object(
                self.client,
                "_get",
                return_value={"task": {"id": "task-1", "status": "PENDING"}},
            ),
            patch(
                "src.integrations.sonarqube.time.monotonic",
                side_effect=[0, 100],
            ),
        ):
            result = self.client.wait_for_ce_task(
                "task-1",
                timeout=10,
                poll_interval=1,
            )

        self.assertFalse(result.success)
        self.assertIn("did not finish", result.error)

    def test_wait_for_ce_task_validates_arguments(self):
        self.assertFalse(self.client.wait_for_ce_task("").success)
        self.assertFalse(
            self.client.wait_for_ce_task("task-1", timeout=0).success
        )
        self.assertFalse(
            self.client.wait_for_ce_task(
                "task-1",
                poll_interval=0,
            ).success
        )


if __name__ == "__main__":
    unittest.main()
