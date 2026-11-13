import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from saphan_agent.capture import OutputLimitExceeded, run_bounded


class CaptureTests(unittest.TestCase):
    def test_output_limit_kills_fast_flood(self):
        with self.assertRaises(OutputLimitExceeded):
            run_bounded(
                [sys.executable, "-c", "import sys; sys.stdout.write('x' * 1000000)"],
                input=b"",
                timeout=5,
                max_output_bytes=64,
            )

    def test_timeout_kills_silent_child(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            run_bounded(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                input=b"",
                timeout=0.1,
                max_output_bytes=64,
            )

    def test_large_input_and_output_do_not_deadlock(self):
        result = run_bounded(
            [sys.executable, "-c", "import sys; data=sys.stdin.buffer.read(); sys.stdout.buffer.write(str(len(data)).encode())"],
            input=b"x" * 1000000,
            timeout=5,
            max_output_bytes=64,
        )
        self.assertEqual(result.stdout, b"1000000")

    def test_stderr_flood_is_not_captured(self):
        result = run_bounded(
            [sys.executable, "-c", "import sys; sys.stderr.write('x' * 1000000); print('ok')"],
            input=b"",
            timeout=5,
            max_output_bytes=64,
        )
        self.assertEqual(result.stdout, b"ok\n")
        self.assertEqual(result.stderr, b"")

    def test_child_runs_in_declared_absolute_workdir(self):
        with tempfile.TemporaryDirectory() as workdir:
            result = run_bounded(
                [sys.executable, "-c", "import os; print(os.getcwd())"],
                input=b"",
                timeout=5,
                max_output_bytes=256,
                cwd=workdir,
            )
            self.assertEqual(result.stdout.decode().strip(), str(Path(workdir).resolve()))
            with self.assertRaisesRegex(ValueError, "process-cwd-relative"):
                run_bounded([sys.executable], input=b"", timeout=5, max_output_bytes=256, cwd="relative")
