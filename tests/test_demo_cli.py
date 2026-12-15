"""Checks for demo behavior at the command-line entry point."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DemoCLITests(unittest.TestCase):
    def test_invalid_trace_parent_reports_a_clean_error(self):
        with tempfile.TemporaryDirectory() as folder:
            trace = Path(folder) / "missing" / "trace.jsonl"
            result = subprocess.run(
                [sys.executable, str(ROOT / "demo.py"), "--trace", str(trace), "--delay", "0"],
                capture_output=True, text=True, check=False,
            )

            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(f"cannot complete run with trace {trace}", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn("Result (finished)", result.stdout)
            self.assertFalse(trace.exists())
