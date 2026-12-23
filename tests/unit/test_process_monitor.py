import subprocess
import unittest

from src.reliability.process_monitor import ProcessMonitor


class FakeProcess:

    def __init__(
        self,
        *,
        pid=123,
        poll_result=None,
        wait_timeout=False,
        terminate_error=None,
    ):
        self.pid = pid
        self.poll_result = poll_result
        self.wait_timeout = wait_timeout
        self.terminate_error = terminate_error
        self.terminated = False
        self.killed = False
        self.waited: list[float | None] = []

    def poll(self):
        return self.poll_result

    def terminate(self):
        if self.terminate_error is not None:
            raise self.terminate_error

        self.terminated = True

    def wait(self, timeout=None):
        self.waited.append(timeout)

        if self.wait_timeout:
            raise subprocess.TimeoutExpired(
                cmd="fake",
                timeout=timeout,
            )

        return 0

    def kill(self):
        self.killed = True


class TestProcessMonitor(unittest.TestCase):

    def test_register_snapshot_and_unregister(self):
        monitor = ProcessMonitor()
        process = FakeProcess(pid=456)

        key = monitor.register(process, "tirion")
        snapshot = monitor.snapshot()

        self.assertEqual(key, 456)
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot[0].pid, 456)
        self.assertEqual(snapshot[0].label, "tirion")
        self.assertIsNone(snapshot[0].returncode)
        self.assertEqual(monitor.active_processes(), [process])
        self.assertTrue(monitor.unregister(process))
        self.assertFalse(monitor.unregister(process))
        self.assertEqual(monitor.snapshot(), [])

    def test_terminate_all_stops_running_process(self):
        monitor = ProcessMonitor()
        process = FakeProcess()
        monitor.register(process, "tirion")

        messages = monitor.terminate_all(timeout=2.0)

        self.assertTrue(process.terminated)
        self.assertFalse(process.killed)
        self.assertEqual(process.waited, [2.0])
        self.assertIn("terminated tirion", messages)
        self.assertEqual(monitor.snapshot(), [])

    def test_terminate_all_skips_exited_process(self):
        monitor = ProcessMonitor()
        process = FakeProcess(poll_result=0)
        monitor.register(process, "omega")

        messages = monitor.terminate_all()

        self.assertFalse(process.terminated)
        self.assertIn("omega already exited", messages)

    def test_terminate_all_kills_process_that_does_not_exit(self):
        monitor = ProcessMonitor()
        process = FakeProcess(wait_timeout=True)
        monitor.register(process, "slow")

        messages = monitor.terminate_all(timeout=0.1)

        self.assertTrue(process.terminated)
        self.assertTrue(process.killed)
        self.assertIn("terminated slow", messages)
        self.assertIn("killed slow", messages)

    def test_terminate_all_handles_termination_error(self):
        monitor = ProcessMonitor()
        process = FakeProcess(
            terminate_error=RuntimeError("cannot terminate")
        )
        monitor.register(process, "broken")

        messages = monitor.terminate_all()

        self.assertTrue(
            any("failed to stop broken" in message for message in messages)
        )
        self.assertEqual(monitor.snapshot(), [])

    def test_negative_timeout_is_rejected(self):
        with self.assertRaises(ValueError):
            ProcessMonitor().terminate_all(timeout=-1)


if __name__ == "__main__":
    unittest.main()
