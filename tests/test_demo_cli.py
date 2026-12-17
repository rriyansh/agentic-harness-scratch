"""Checks for demo behavior at the command-line entry point."""
import json
import shutil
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

    def test_trace_must_not_modify_demo_inputs_or_hardlinks(self):
        with tempfile.TemporaryDirectory() as folder:
            checkout = Path(folder)
            shutil.copy2(ROOT / "demo.py", checkout)
            for name in ("examples", "harness", "release_check"):
                shutil.copytree(ROOT / name, checkout / name)
            note = checkout / "examples" / "field-notes.txt"
            junit = checkout / "examples" / "packets" / "go" / "tests.xml"
            alias = checkout / "alias.jsonl"
            try:
                alias.hardlink_to(junit)
            except (OSError, NotImplementedError):
                alias = None
            cases = [(note, note, []), (junit, junit, ["--packet", "go"])]
            if alias is not None:
                cases.append((alias, junit, ["--packet", "go"]))
            for trace, source, packet in cases:
                with self.subTest(trace=trace):
                    original = source.read_bytes()
                    run = subprocess.run(
                        [sys.executable, str(checkout / "demo.py"), "--json", "--trace",
                         str(trace), *packet],
                        capture_output=True, text=True, check=False, timeout=10,
                    )
                    self.assertEqual(run.returncode, 2, run.stderr)
                    self.assertIn("an evidence input", run.stderr)
                    self.assertEqual(run.stdout, "")
                    self.assertEqual(source.read_bytes(), original)

    def test_newline_terminated_unrelated_file_remains_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            trace = Path(folder) / "existing.txt"
            for original in (b"Quarterly notes\n", b'{"note":"keep this"}\n', b'{broken}\n'):
                with self.subTest(original=original):
                    trace.write_bytes(original)
                    result = subprocess.run(
                        [sys.executable, str(ROOT / "demo.py"), "--trace", str(trace), "--json"],
                        capture_output=True, text=True, check=False, timeout=10,
                    )
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertFalse(result.stdout)
                    self.assertIn("does not end with a trace record", result.stderr)
                    self.assertEqual(trace.read_bytes(), original)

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
