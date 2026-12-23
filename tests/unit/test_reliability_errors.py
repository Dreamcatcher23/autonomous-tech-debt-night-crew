import os
import unittest
from unittest.mock import patch

from src.reliability.errors import (
    ErrorCategory,
    build_error_report,
    classify_exception,
)
from src.reliability.limits import ExecutionTimeLimitExceeded
from src.remediation.change_control import ChangeControlError
from src.remediation.omega_analysis import OmegaAnalysisError


class TestReliabilityErrors(unittest.TestCase):

    def test_timeout_classification(self):
        category = classify_exception(
            ExecutionTimeLimitExceeded("too slow")
        )

        self.assertEqual(category, ErrorCategory.TIMEOUT)

    def test_configuration_classification(self):
        self.assertEqual(
            classify_exception(ValueError("bad config")),
            ErrorCategory.CONFIGURATION,
        )

    def test_change_control_classification(self):
        self.assertEqual(
            classify_exception(ChangeControlError("unsafe")),
            ErrorCategory.CHANGE_CONTROL,
        )

    def test_integration_classification(self):
        category = classify_exception(
            OmegaAnalysisError("Omega failed")
        )

        self.assertEqual(category, ErrorCategory.INTEGRATION)

    def test_unknown_classification(self):
        self.assertEqual(
            classify_exception(KeyError("missing")),
            ErrorCategory.UNKNOWN,
        )

    @patch.dict(
        os.environ,
        {"TEST_API_KEY": "super-secret-value"},
    )
    def test_error_report_redacts_secret(self):
        error = OmegaAnalysisError(
            "failed with super-secret-value and Bearer abc123"
        )

        report = build_error_report(error)

        self.assertEqual(report.error_type, "OmegaAnalysisError")
        self.assertEqual(report.category, "integration")
        self.assertTrue(report.retryable)
        self.assertNotIn("super-secret-value", report.message)
        self.assertNotIn("abc123", report.message)
        self.assertIn("REDACTED", report.message)

    def test_error_report_serializes(self):
        report = build_error_report(ValueError("bad"))

        self.assertEqual(
            report.to_dict(),
            {
                "error_type": "ValueError",
                "message": "bad",
                "category": "configuration",
                "retryable": False,
            },
        )


if __name__ == "__main__":
    unittest.main()
