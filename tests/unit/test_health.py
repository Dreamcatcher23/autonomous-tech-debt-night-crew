import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.integrations.sonarqube import SonarQubeClient, SonarQubeResult
from src.orchestrator.config import PipelineConfig
from src.reliability.health import (
    DockerHealthCheck,
    HealthChecker,
    HealthStatus,
    OmegaHealthCheck,
    SonarQubeHealthCheck,
    TirionHealthCheck,
    build_default_health_checks,
)


class TestTirionHealthCheck(unittest.TestCase):

    def test_found_executable_is_healthy(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "tirion.exe"
            executable.write_text("", encoding="utf-8")

            status = TirionHealthCheck(
                executable=executable
            ).check()

        self.assertTrue(status.healthy)
        self.assertEqual(status.name, "tirion")

    def test_missing_executable_is_unhealthy(self):
        with tempfile.TemporaryDirectory() as directory:
            status = TirionHealthCheck(
                executable=Path(directory) / "missing.exe"
            ).check()

        self.assertFalse(status.healthy)
        self.assertIn("not found", status.details)

    @patch("src.reliability.health.subprocess.run")
    def test_probe_success(self, mock_run):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "tirion.exe"
            executable.write_text("", encoding="utf-8")
            mock_run.return_value = Mock(returncode=0, stdout="1.0", stderr="")

            status = TirionHealthCheck(
                executable=executable,
                run_probe=True,
            ).check()

        self.assertTrue(status.healthy)
        mock_run.assert_called_once()

    @patch("src.reliability.health.subprocess.run")
    def test_probe_failure(self, mock_run):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "tirion.exe"
            executable.write_text("", encoding="utf-8")
            mock_run.return_value = Mock(returncode=1, stdout="", stderr="bad")

            status = TirionHealthCheck(
                executable=executable,
                run_probe=True,
            ).check()

        self.assertFalse(status.healthy)
        self.assertIn("exited with code 1", status.details)

    @patch("src.reliability.health.subprocess.run")
    def test_probe_timeout(self, mock_run):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "tirion.exe"
            executable.write_text("", encoding="utf-8")
            mock_run.side_effect = subprocess.TimeoutExpired(
                cmd="tirion",
                timeout=10,
            )

            status = TirionHealthCheck(
                executable=executable,
                run_probe=True,
            ).check()

        self.assertFalse(status.healthy)
        self.assertIn("probe failed", status.details)


    def test_wsl_executable_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "tirion.exe"
            executable.write_text("", encoding="utf-8")

            with (
                patch(
                    "src.reliability.health.shutil.which",
                    return_value=None,
                ),
                patch(
                    "src.reliability.health.is_wsl_environment",
                    return_value=True,
                ),
                patch(
                    "src.reliability.health.get_windows_local_app_data",
                    return_value=r"C:\\Users\\Test\\AppData\\Local",
                ),
                patch(
                    "src.reliability.health.windows_to_wsl_path",
                    return_value=executable,
                ),
            ):
                status = TirionHealthCheck().check()

        self.assertTrue(status.healthy)
        self.assertEqual(status.name, "tirion")


class TestOmegaHealthCheck(unittest.TestCase):

    def test_healthy_omega_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "src" / "server.ts").write_text(
                "// server",
                encoding="utf-8",
            )
            (root / "node_modules").mkdir()

            with (
                patch(
                    "src.reliability.health.shutil.which",
                    return_value="/usr/bin/npx",
                ),
                patch.dict(
                    os.environ,
                    {"FIREWORKS_API_KEY": "test-key"},
                ),
            ):
                status = OmegaHealthCheck(
                    root,
                    require_workspace=False,
                ).check()

        self.assertTrue(status.healthy)

    def test_missing_omega_prerequisites(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            with (
                patch(
                    "src.reliability.health.shutil.which",
                    return_value=None,
                ),
                patch.dict(os.environ, {}, clear=True),
            ):
                status = OmegaHealthCheck(
                    root,
                    require_workspace=False,
                ).check()

        self.assertFalse(status.healthy)
        self.assertIn("server.ts", status.details)
        self.assertIn("node_modules", status.details)
        self.assertIn("npx", status.details)
        self.assertIn("FIREWORKS_API_KEY", status.details)


class TestSonarQubeHealthCheck(unittest.TestCase):

    def test_up_status_is_healthy(self):
        client = Mock()
        client.get_system_status.return_value = SonarQubeResult(
            success=True,
            data={"status": "UP"},
        )

        status = SonarQubeHealthCheck(client=client).check()

        self.assertTrue(status.healthy)
        self.assertIn("UP", status.details)

    def test_down_status_is_unhealthy(self):
        client = Mock()
        client.get_system_status.return_value = SonarQubeResult(
            success=True,
            data={"status": "DOWN"},
        )

        status = SonarQubeHealthCheck(client=client).check()

        self.assertFalse(status.healthy)
        self.assertIn("DOWN", status.details)

    def test_api_failure_is_unhealthy(self):
        client = Mock()
        client.get_system_status.return_value = SonarQubeResult(
            success=False,
            data=None,
            error="connection refused",
        )

        status = SonarQubeHealthCheck(client=client).check()

        self.assertFalse(status.healthy)
        self.assertIn("connection refused", status.details)

    @patch.dict(os.environ, {}, clear=True)
    def test_missing_token_is_unhealthy(self):
        status = SonarQubeHealthCheck().check()

        self.assertFalse(status.healthy)
        self.assertIn("SONAR_TOKEN", status.details)

    @patch("src.integrations.sonarqube.SonarQubeClient._get")
    def test_client_system_status_method(self, mock_get):
        mock_get.return_value = {"status": "UP"}
        client = SonarQubeClient(token="test-token")

        result = client.get_system_status()

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "UP")
        mock_get.assert_called_once_with("/api/system/status", {})

    @patch("src.integrations.sonarqube.SonarQubeClient._get")
    def test_client_system_status_failure(self, mock_get):
        mock_get.side_effect = RuntimeError("API down")
        client = SonarQubeClient(token="test-token")

        result = client.get_system_status()

        self.assertFalse(result.success)
        self.assertIn("API down", result.error)


class TestDockerHealthCheck(unittest.TestCase):

    @patch("src.reliability.health.subprocess.run")
    def test_docker_success(self, mock_run):
        mock_run.return_value = Mock(
            returncode=0,
            stdout="27.0.1",
            stderr="",
        )

        status = DockerHealthCheck().check()

        self.assertTrue(status.healthy)
        self.assertIn("27.0.1", status.details)

    @patch("src.reliability.health.subprocess.run")
    def test_docker_failure(self, mock_run):
        mock_run.return_value = Mock(
            returncode=1,
            stdout="",
            stderr="permission denied",
        )

        status = DockerHealthCheck().check()

        self.assertFalse(status.healthy)
        self.assertIn("permission denied", status.details)

    @patch("src.reliability.health.subprocess.run")
    def test_docker_timeout(self, mock_run):
        mock_run.side_effect = subprocess.TimeoutExpired(
            cmd="docker",
            timeout=10,
        )

        status = DockerHealthCheck().check()

        self.assertFalse(status.healthy)
        self.assertIn("health check failed", status.details)


class TestHealthChecker(unittest.TestCase):

    def test_runs_all_checks_and_handles_exceptions(self):
        healthy = Mock()
        healthy.name = "healthy"
        healthy.check.return_value = HealthStatus(
            name="healthy",
            healthy=True,
            details="ok",
        )
        unhealthy = Mock()
        unhealthy.name = "unhealthy"
        unhealthy.check.return_value = HealthStatus(
            name="unhealthy",
            healthy=False,
            details="bad",
        )
        broken = Mock()
        broken.name = "broken"
        broken.check.side_effect = RuntimeError("boom")
        checker = HealthChecker([healthy, unhealthy, broken])

        statuses = checker.run_all()

        self.assertEqual(len(statuses), 3)
        self.assertTrue(statuses[0].healthy)
        self.assertFalse(statuses[1].healthy)
        self.assertFalse(statuses[2].healthy)
        self.assertIn("RuntimeError", statuses[2].details)
        self.assertFalse(checker.all_healthy())

    def test_all_healthy(self):
        check = Mock()
        check.name = "ok"
        check.check.return_value = HealthStatus(
            name="ok",
            healthy=True,
            details="ok",
        )

        self.assertTrue(HealthChecker([check]).all_healthy())

    def test_default_health_checks_cover_required_services(self):
        config = PipelineConfig()
        checks = build_default_health_checks(config)

        self.assertEqual(
            {check.name for check in checks},
            {"tirion", "omega", "sonarqube", "docker"},
        )

    def test_health_status_serializes(self):
        status = HealthStatus(
            name="test",
            healthy=True,
            details="ok",
            latency_seconds=0.5,
        )

        self.assertEqual(
            status.to_dict(),
            {
                "name": "test",
                "healthy": True,
                "details": "ok",
                "latency_seconds": 0.5,
            },
        )


if __name__ == "__main__":
    unittest.main()
