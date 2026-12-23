import signal
import unittest
from unittest.mock import patch

from src.reliability.shutdown import ShutdownController


class TestShutdownController(unittest.TestCase):

    def test_request_shutdown_sets_reason_once(self):
        controller = ShutdownController()

        self.assertFalse(controller.is_requested)
        controller.request_shutdown("first reason")
        controller.request_shutdown("second reason")

        self.assertTrue(controller.is_requested)
        self.assertEqual(controller.reason, "first reason")

    def test_wait_returns_true_after_request(self):
        controller = ShutdownController()
        controller.request_shutdown("stop")

        self.assertTrue(controller.wait(0.01))

    def test_reset_clears_request(self):
        controller = ShutdownController()
        controller.request_shutdown("stop")

        controller.reset()

        self.assertFalse(controller.is_requested)
        self.assertEqual(controller.reason, "")

    def test_signal_handler_requests_shutdown_and_restores(self):
        controller = ShutdownController()
        installed = {}

        def fake_signal(signum, handler):
            installed[signum] = handler

        with (
            patch(
                "src.reliability.shutdown.signal.getsignal",
                return_value="previous-handler",
            ),
            patch(
                "src.reliability.shutdown.signal.signal",
                side_effect=fake_signal,
            ),
        ):
            with controller.install_signal_handlers(
                signals=(signal.SIGINT,)
            ):
                handler = installed[signal.SIGINT]
                handler(signal.SIGINT, None)

                self.assertTrue(controller.is_requested)
                self.assertIn("signal", controller.reason)

            self.assertEqual(
                installed[signal.SIGINT],
                "previous-handler",
            )

    def test_signal_installation_errors_are_ignored(self):
        controller = ShutdownController()

        with patch(
            "src.reliability.shutdown.signal.signal",
            side_effect=ValueError("not main thread"),
        ):
            with controller.install_signal_handlers(
                signals=(signal.SIGINT,)
            ):
                self.assertFalse(controller.is_requested)


if __name__ == "__main__":
    unittest.main()
