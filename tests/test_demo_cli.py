"""Checks for demo behavior at the command-line entry point."""
import json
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

    def test_json_summaries_correlate_with_each_run_in_a_shared_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            trace = Path(folder) / "trace.jsonl"
            summaries = []
            for _ in range(2):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "demo.py"), "--trace", str(trace), "--json"],
                    capture_output=True, text=True, check=False, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(result.stdout.splitlines()), 1)
                summary = json.loads(result.stdout)
                self.assertEqual(set(summary), {"schema_version", "run_id", "status", "steps", "outcomes", "step_records"})
                self.assertEqual(summary["schema_version"], 1)
                self.assertEqual(summary["status"], "finished")
                self.assertEqual(summary["steps"], 4)
                self.assertEqual(summary["outcomes"], {"allowed": 2, "denied": 1, "finished": 1})
                self.assertEqual(summary["step_records"], [
                    {"tool": "echo", "status": "allowed"},
                    {"tool": "bash_mock", "status": "denied"},
                    {"tool": "file_read", "status": "allowed"},
                    {"tool": None, "status": "finished"},
                ])
                summaries.append(summary)

            self.assertNotEqual(summaries[0]["run_id"], summaries[1]["run_id"])
            events = [json.loads(line) for line in trace.read_text().splitlines()]
            self.assertEqual([event["run_id"] for event in events],
                             [summary["run_id"] for summary in summaries for _ in range(4)])

    def test_unterminated_trace_remains_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            trace = Path(folder) / "trace.jsonl"
            for original in (b'{"run_id":"interrupted"', b'{"run_id":"complete"}'):
                with self.subTest(original=original):
                    trace.write_bytes(original)
                    result = subprocess.run(
                        [sys.executable, str(ROOT / "demo.py"), "--trace", str(trace), "--json"],
                        capture_output=True, text=True, check=False, timeout=10,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertFalse(result.stdout)
                    self.assertIn("existing trace does not end with a newline", result.stderr)
                    self.assertEqual(trace.read_bytes(), original)
