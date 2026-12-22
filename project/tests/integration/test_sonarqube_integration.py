
import unittest
from unittest.mock import Mock, patch

from src.integrations.sonarqube import SonarQubeClient


class TestSonarQubeInitialization(unittest.TestCase):

    def test_successful_initialization(self):
        client = SonarQubeClient(token="test-token")

        self.assertEqual(client.host_url, "http://localhost:9000")
        self.assertEqual(
            client.project_key,
            "Autonomous-Tech-Debt-Night-Crew",
        )
        self.assertEqual(client.token, "test-token")

    @patch.dict("os.environ", {}, clear=True)
    def test_missing_token(self):
        with self.assertRaisesRegex(ValueError, "SONAR_TOKEN"):
            SonarQubeClient()

    def test_invalid_host_url(self):
        with self.assertRaisesRegex(ValueError, "Invalid"):
            SonarQubeClient(
                host_url="invalid-host",
                token="test-token",
            )

    def test_empty_project_key(self):
        with self.assertRaisesRegex(ValueError, "project key"):
            SonarQubeClient(
                project_key=" ",
                token="test-token",
            )

    def test_invalid_timeout(self):
        with self.assertRaisesRegex(ValueError, "Timeout"):
            SonarQubeClient(token="test-token", timeout=0)


class TestSonarQubeAPI(unittest.TestCase):

    def setUp(self):
        self.client = SonarQubeClient(token="test-token")

    @patch("src.integrations.sonarqube.urlopen")
    def test_successful_get_request(self, mock_urlopen):
        response = Mock()
        response.read.return_value = b'{"status": "OK"}'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        mock_urlopen.return_value = response

        result = self.client._get("/api/test", {"key": "value"})

        self.assertEqual(result, {"status": "OK"})

        request = mock_urlopen.call_args.args[0]

        self.assertEqual(
            request.get_header("Authorization"),
            "Bearer test-token",
        )

    @patch("src.integrations.sonarqube.urlopen")
    def test_http_error(self, mock_urlopen):
        from urllib.error import HTTPError

        mock_urlopen.side_effect = HTTPError(
            url="http://localhost:9000/api/test",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=None,
        )

        with self.assertRaisesRegex(RuntimeError, "HTTP 401"):
            self.client._get("/api/test", {})

    @patch("src.integrations.sonarqube.urlopen")
    def test_connection_error(self, mock_urlopen):
        from urllib.error import URLError

        mock_urlopen.side_effect = URLError("Connection refused")

        with self.assertRaisesRegex(RuntimeError, "Could not connect"):
            self.client._get("/api/test", {})

    @patch("src.integrations.sonarqube.urlopen")
    def test_timeout_error(self, mock_urlopen):
        mock_urlopen.side_effect = TimeoutError("Timed out")

        with self.assertRaisesRegex(RuntimeError, "timed out"):
            self.client._get("/api/test", {})

    @patch("src.integrations.sonarqube.urlopen")
    def test_invalid_json(self, mock_urlopen):
        response = Mock()
        response.read.return_value = b"not-json"
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        mock_urlopen.return_value = response

        with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
            self.client._get("/api/test", {})

    @patch("src.integrations.sonarqube.urlopen")
    def test_unexpected_json_format(self, mock_urlopen):
        response = Mock()
        response.read.return_value = b'["unexpected"]'
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        mock_urlopen.return_value = response

        with self.assertRaisesRegex(RuntimeError, "response format"):
            self.client._get("/api/test", {})


class TestSonarQubeOperations(unittest.TestCase):

    def setUp(self):
        self.client = SonarQubeClient(token="test-token")

    def test_quality_gate_success(self):
        with patch.object(
            self.client,
            "_get",
            return_value={
                "projectStatus": {
                    "status": "OK",
                    "conditions": [],
                }
            },
        ):
            result = self.client.get_quality_gate()

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "OK")

    def test_quality_gate_failure(self):
        with patch.object(
            self.client,
            "_get",
            side_effect=RuntimeError("API unavailable"),
        ):
            result = self.client.get_quality_gate()

        self.assertFalse(result.success)
        self.assertIn("API unavailable", result.error)

    def test_metrics_success(self):
        with patch.object(
            self.client,
            "_get",
            return_value={
                "component": {
                    "key": "test-project",
                    "name": "Test Project",
                    "measures": [
                        {"metric": "coverage", "value": "100.0"}
                    ],
                }
            },
        ):
            result = self.client.get_metrics()

        self.assertTrue(result.success)
        self.assertEqual(result.data["project_key"], "test-project")
        self.assertEqual(len(result.data["measures"]), 1)

    def test_metrics_failure(self):
        with patch.object(
            self.client,
            "_get",
            side_effect=RuntimeError("Metrics unavailable"),
        ):
            result = self.client.get_metrics()

        self.assertFalse(result.success)
        self.assertIn("Metrics unavailable", result.error)

    def test_issues_success(self):
        with patch.object(
            self.client,
            "_get",
            return_value={
                "issues": [{"key": "issue-1"}],
                "total": 1,
                "paging": {"pageIndex": 1},
            },
        ):
            result = self.client.get_issues()

        self.assertTrue(result.success)
        self.assertEqual(result.data["total"], 1)

    def test_issues_with_type_filter(self):
        with patch.object(
            self.client,
            "_get",
            return_value={
                "issues": [{"key": "issue-1", "type": "BUG"}],
                "total": 1,
                "paging": {"pageIndex": 1},
            },
        ) as mock_get:
            result = self.client.get_issues(
                issue_types=["BUG", "VULNERABILITY"]
            )

        self.assertTrue(result.success)
        self.assertEqual(result.data["total"], 1)

        params = mock_get.call_args.args[1]

        self.assertEqual(
            params["types"],
            "BUG,VULNERABILITY",
        )

    def test_issues_invalid_pagination(self):
        result = self.client.get_issues(page=0)

        self.assertFalse(result.success)
        self.assertIn("pagination", result.error)

        result = self.client.get_issues(page_size=501)

        self.assertFalse(result.success)

    def test_issues_failure(self):
        with patch.object(
            self.client,
            "_get",
            side_effect=RuntimeError("Issues unavailable"),
        ):
            result = self.client.get_issues()

        self.assertFalse(result.success)
        self.assertIn("Issues unavailable", result.error)

    def test_project_report_success(self):
        with (
            patch.object(
                self.client,
                "get_quality_gate",
                return_value=Mock(success=True, data={"status": "OK"}),
            ),
            patch.object(
                self.client,
                "get_metrics",
                return_value=Mock(success=True, data={"measures": []}),
            ),
            patch.object(
                self.client,
                "get_issues",
                return_value=Mock(success=True, data={"issues": []}),
            ),
        ):
            result = self.client.get_project_report()

        self.assertTrue(result.success)
        self.assertEqual(result.data["quality_gate"]["status"], "OK")

    def test_project_report_stops_on_quality_gate_failure(self):
        with patch.object(
            self.client,
            "get_quality_gate",
            return_value=Mock(
                success=False,
                data=None,
                error="Quality Gate unavailable",
            ),
        ):
            result = self.client.get_project_report()

        self.assertFalse(result.success)
        self.assertIn("Quality Gate unavailable", result.error)

    def test_project_report_stops_on_metrics_failure(self):
        with (
            patch.object(
                self.client,
                "get_quality_gate",
                return_value=Mock(success=True, data={}),
            ),
            patch.object(
                self.client,
                "get_metrics",
                return_value=Mock(
                    success=False,
                    data=None,
                    error="Metrics unavailable",
                ),
            ),
        ):
            result = self.client.get_project_report()

        self.assertFalse(result.success)
        self.assertIn("Metrics unavailable", result.error)

    def test_project_report_stops_on_issues_failure(self):
        with (
            patch.object(
                self.client,
                "get_quality_gate",
                return_value=Mock(success=True, data={}),
            ),
            patch.object(
                self.client,
                "get_metrics",
                return_value=Mock(success=True, data={}),
            ),
            patch.object(
                self.client,
                "get_issues",
                return_value=Mock(
                    success=False,
                    data=None,
                    error="Issues unavailable",
                ),
            ),
        ):
            result = self.client.get_project_report()

        self.assertFalse(result.success)
        self.assertIn("Issues unavailable", result.error)


if __name__ == "__main__":
    unittest.main()
