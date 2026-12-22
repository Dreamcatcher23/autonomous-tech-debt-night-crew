import io
import json
import logging
import os
import unittest
from unittest.mock import patch

from src.reliability.logging import (
    JsonFormatter,
    configure_logging,
    log_event,
)


class TestReliabilityLogging(unittest.TestCase):

    @patch.dict(
        os.environ,
        {"TEST_API_KEY": "super-secret-value"},
    )
    def test_log_event_writes_redacted_json(self):
        stream = io.StringIO()
        logger = configure_logging(
            "INFO",
            stream=stream,
            logger_name="nightcrew.test.event",
        )

        log_event(
            logger,
            "test_event",
            message="failed with super-secret-value",
            token="abc123",
            count=2,
        )

        payload = json.loads(stream.getvalue().strip())

        self.assertEqual(payload["event"], "test_event")
        self.assertEqual(payload["level"], "INFO")
        self.assertNotIn("super-secret-value", payload["message"])
        self.assertIn("REDACTED", payload["message"])
        self.assertEqual(payload["fields"]["token"], "[REDACTED]")
        self.assertEqual(payload["fields"]["count"], 2)

    def test_nested_fields_are_redacted(self):
        stream = io.StringIO()
        logger = configure_logging(
            "INFO",
            stream=stream,
            logger_name="nightcrew.test.nested",
        )

        log_event(
            logger,
            "nested_event",
            nested={
                "password": "hidden",
                "note": "Authorization: Bearer abc123",
            },
        )

        payload = json.loads(stream.getvalue().strip())
        nested = payload["fields"]["nested"]

        self.assertEqual(nested["password"], "[REDACTED]")
        self.assertNotIn("abc123", nested["note"])
        self.assertIn("REDACTED", nested["note"])

    def test_exception_text_is_redacted(self):
        stream = io.StringIO()
        logger = configure_logging(
            "INFO",
            stream=stream,
            logger_name="nightcrew.test.exception",
        )

        try:
            raise RuntimeError("Authorization: Bearer abc123")
        except RuntimeError:
            logger.error(
                "failure",
                exc_info=True,
                extra={"event": "failure"},
            )

        payload = json.loads(stream.getvalue().strip())

        self.assertNotIn("abc123", payload["exception"])
        self.assertIn("REDACTED", payload["exception"])

    def test_configure_logging_is_idempotent(self):
        logger_name = "nightcrew.test.idempotent"
        logger = configure_logging(
            "INFO",
            stream=io.StringIO(),
            logger_name=logger_name,
        )
        logger = configure_logging(
            "DEBUG",
            stream=io.StringIO(),
            logger_name=logger_name,
        )

        handlers = [
            handler
            for handler in logger.handlers
            if getattr(handler, "_nightcrew_handler", False)
        ]

        self.assertEqual(len(handlers), 1)
        self.assertEqual(logger.level, logging.DEBUG)

    def test_invalid_log_level_is_rejected(self):
        with self.assertRaises(ValueError):
            configure_logging(
                "NOT_A_LEVEL",
                logger_name="nightcrew.test.invalid",
            )

    def test_formatter_handles_no_fields(self):
        formatter = JsonFormatter()
        record = logging.LogRecord(
            "nightcrew.test",
            logging.INFO,
            __file__,
            1,
            "plain message",
            (),
            None,
        )

        payload = json.loads(formatter.format(record))

        self.assertEqual(payload["message"], "plain message")
        self.assertEqual(payload["event"], "plain message")
        self.assertNotIn("fields", payload)


if __name__ == "__main__":
    unittest.main()
