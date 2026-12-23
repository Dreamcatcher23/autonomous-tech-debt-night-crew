import unittest
from unittest.mock import Mock

from src.monitoring.progress import ProgressReporter


class FakeClock:

    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestProgressReporter(unittest.TestCase):

    def test_maybe_report_respects_interval_and_force(self):
        clock = FakeClock()
        reports: list[dict] = []
        logger = Mock()
        reporter = ProgressReporter(
            10.0,
            clock=clock,
            callback=reports.append,
            logger=logger,
        )

        self.assertFalse(reporter.maybe_report({"cycles": 0}))
        clock.advance(5)
        self.assertFalse(reporter.maybe_report({"cycles": 1}))
        clock.advance(5)
        self.assertTrue(reporter.maybe_report({"cycles": 2}))
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0], {"cycles": 2})
        self.assertEqual(reporter.reports_sent, 1)
        self.assertEqual(logger.log.call_count, 1)

        clock.advance(1)
        self.assertFalse(reporter.maybe_report({"cycles": 3}))
        self.assertTrue(reporter.force_report({"cycles": 4}))
        self.assertEqual(len(reports), 2)
        self.assertEqual(reporter.reports_sent, 2)

    def test_force_report_at_start(self):
        clock = FakeClock()
        reports: list[dict] = []
        reporter = ProgressReporter(
            10.0,
            clock=clock,
            callback=reports.append,
            logger=Mock(),
        )

        self.assertTrue(reporter.force_report({"status": "started"}))
        self.assertEqual(reports, [{"status": "started"}])

    def test_invalid_interval_is_rejected(self):
        for interval in (0, -1):
            with self.subTest(interval=interval):
                with self.assertRaises(ValueError):
                    ProgressReporter(interval)


if __name__ == "__main__":
    unittest.main()
