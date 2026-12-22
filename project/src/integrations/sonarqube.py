
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DEFAULT_HOST = "http://localhost:9000"
DEFAULT_PROJECT_KEY = "Autonomous-Tech-Debt-Night-Crew"

DEFAULT_METRICS = [
    "coverage",
    "new_coverage",
    "bugs",
    "vulnerabilities",
    "code_smells",
    "duplicated_lines_density",
    "reliability_rating",
    "security_rating",
    "sqale_rating",
    "ncloc",
]


@dataclass
class SonarQubeResult:
    success: bool
    data: dict[str, Any] | None
    error: str | None = None


class SonarQubeClient:

    def __init__(
        self,
        host_url: str = DEFAULT_HOST,
        project_key: str = DEFAULT_PROJECT_KEY,
        token: str | None = None,
        timeout: int = 30,
    ) -> None:

        self.host_url = host_url.rstrip("/")
        self.project_key = project_key
        self.token = token or os.environ.get("SONAR_TOKEN")
        self.timeout = timeout

        if not self.token:
            raise ValueError(
                "SONAR_TOKEN environment variable is missing."
            )

        if not self.host_url.startswith(("http://", "https://")):
            raise ValueError("Invalid SonarQube host URL.")

        if not self.project_key.strip():
            raise ValueError("SonarQube project key cannot be empty.")

        if self.timeout <= 0:
            raise ValueError("Timeout must be greater than zero.")

    def _get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:

        query = urlencode(params, doseq=True)
        url = f"{self.host_url}{endpoint}?{query}"

        request = Request(
            url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/json",
            },
            method="GET",
        )

        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = response.read().decode("utf-8")

        except HTTPError as exc:
            raise RuntimeError(
                f"SonarQube API returned HTTP {exc.code}."
            ) from exc

        except URLError as exc:
            raise RuntimeError(
                f"Could not connect to SonarQube: {exc.reason}"
            ) from exc

        except TimeoutError as exc:
            raise RuntimeError(
                "SonarQube API request timed out."
            ) from exc

        try:
            result = json.loads(payload)

        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "SonarQube returned invalid JSON."
            ) from exc

        if not isinstance(result, dict):
            raise RuntimeError(
                "Unexpected SonarQube API response format."
            )

        return result

    def get_quality_gate(self) -> SonarQubeResult:
        """Retrieve the project's Quality Gate status."""

        try:
            data = self._get(
                "/api/qualitygates/project_status",
                {"projectKey": self.project_key},
            )

            return SonarQubeResult(
                success=True,
                data=data.get("projectStatus", {}),
            )

        except RuntimeError as exc:
            return SonarQubeResult(
                success=False,
                data=None,
                error=str(exc),
            )

    def get_metrics(
        self,
        metrics: list[str] | None = None,
    ) -> SonarQubeResult:
        """Retrieve project measures and quality metrics."""

        try:
            data = self._get(
                "/api/measures/component",
                {
                    "component": self.project_key,
                    "metricKeys": ",".join(metrics or DEFAULT_METRICS),
                },
            )

            component = data.get("component", {})

            return SonarQubeResult(
                success=True,
                data={
                    "project_key": component.get("key"),
                    "project_name": component.get("name"),
                    "measures": component.get("measures", []),
                },
            )

        except RuntimeError as exc:
            return SonarQubeResult(
                success=False,
                data=None,
                error=str(exc),
            )

    def get_issues(
        self,
        page: int = 1,
        page_size: int = 100,
        issue_types: list[str] | None = None,
    ) -> SonarQubeResult:
        """Retrieve issues for the configured project."""

        if page < 1 or page_size < 1 or page_size > 500:
            return SonarQubeResult(
                success=False,
                data=None,
                error="Invalid pagination parameters.",
            )

        params: dict[str, Any] = {
            "componentKeys": self.project_key,
            "p": page,
            "ps": page_size,
        }

        if issue_types:
            params["types"] = ",".join(issue_types)

        try:
            data = self._get(
                "/api/issues/search",
                params,
            )

            return SonarQubeResult(
                success=True,
                data={
                    "issues": data.get("issues", []),
                    "total": data.get("total", 0),
                    "paging": data.get("paging", {}),
                },
            )

        except RuntimeError as exc:
            return SonarQubeResult(
                success=False,
                data=None,
                error=str(exc),
            )

    def get_project_report(self) -> SonarQubeResult:
        """Retrieve a combined read-only project quality report."""

        quality_gate = self.get_quality_gate()

        if not quality_gate.success:
            return quality_gate

        metrics = self.get_metrics()

        if not metrics.success:
            return metrics

        issues = self.get_issues()

        if not issues.success:
            return issues

        return SonarQubeResult(
            success=True,
            data={
                "project_key": self.project_key,
                "quality_gate": quality_gate.data,
                "metrics": metrics.data,
                "issues": issues.data,
            },
        )
