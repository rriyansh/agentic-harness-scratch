import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from harness.loop import Step
from harness.trace import Trace


ROOT = Path(__file__).resolve().parents[1]


class VerifyTraceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.trace = Path(folder.name) / "trace.jsonl"
        self.summary = Path(folder.name) / "summary.json"
        for _ in range(2):
            run = self.run_cli("demo.py", "--json", "--trace", self.trace)
            self.assertEqual(run.returncode, 0, run.stderr)
        self.summary.write_text(run.stdout, encoding="utf-8")
        self.lines = self.trace.read_bytes().splitlines(keepends=True)

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, *args], cwd=ROOT, capture_output=True, text=True, timeout=10,
        )

    def verify(self):
        return self.run_cli("-m", "harness.verify_trace", self.summary, self.trace)

    def test_matches_run_in_shared_trace_without_writing(self):
        before = self.trace.read_bytes(), self.summary.read_bytes()
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Verified 4 trace steps", result.stdout)
        self.assertEqual(before, (self.trace.read_bytes(), self.summary.read_bytes()))

    def test_missing_run_and_truncated_or_reordered_steps_mismatch(self):
        for lines in (self.lines[:4], self.lines[:-1], self.lines[:-2] + self.lines[-2:][::-1]):
            with self.subTest(lines=lines):
                self.trace.write_bytes(b"".join(lines))
                self.assertEqual(self.verify().returncode, 1)

    def test_changed_tool_with_same_outcome_is_a_mismatch(self):
        event = json.loads(self.lines[-2])
        event["tool"] = "echo"
        self.lines[-2] = json.dumps(event).encode() + b"\n"
        self.trace.write_bytes(b"".join(self.lines))
        result = self.verify()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("trace tool or status", result.stderr)

    def test_legacy_non_packet_summary_still_verifies(self):
        legacy = json.loads(self.summary.read_text())
        del legacy["step_records"]
        self.summary.write_text(json.dumps(legacy), encoding="utf-8")
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_changed_outcomes_mismatch(self):
        event = json.loads(self.lines[-2])
        event["status"] = "denied"
        self.lines[-2] = json.dumps(event).encode() + b"\n"
        self.trace.write_bytes(b"".join(self.lines))
        result = self.verify()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("tool or status", result.stderr)

    def test_malformed_oversized_or_unterminated_trace_is_input_error(self):
        for line in (b'{}', b'{broken}\n', b" " * 65536 + b"{}\n"):
            with self.subTest(length=len(line)):
                self.trace.write_bytes(b"".join(self.lines) + line)
                result = self.verify()
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_duplicate_json_keys_are_invalid_in_summary_and_trace(self):
        summary_bytes = self.summary.read_bytes()
        self.summary.write_bytes(summary_bytes.replace(b"{", b'{"steps": 4, ', 1))
        self.assertEqual(self.verify().returncode, 2)
        self.summary.write_bytes(summary_bytes)

        duplicate = self.lines[-1].replace(b"{", b'{"status": "finished", ', 1)
        self.trace.write_bytes(b"".join(self.lines[:-1]) + duplicate)
        result = self.verify()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("trace line", result.stderr)

    def test_writer_rejects_oversized_serialized_record_before_append(self):
        before = self.trace.read_bytes()
        step = Step(1, "", None, "finished", "é" * 12000, 0)
        recorder = Trace(self.trace, include_observation=True)
        with self.assertRaisesRegex(OSError, "trace record exceeds 64 KiB"):
            recorder.append(recorder.new_run(), step)
        self.assertEqual(self.trace.read_bytes(), before)
        self.assertEqual(self.verify().returncode, 0)

    def test_invalid_summary_is_input_error(self):
        summary = json.loads(self.summary.read_text())
        summary["steps"] = True
        self.summary.write_text(json.dumps(summary), encoding="utf-8")
        result = self.verify()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("version 1 schema", result.stderr)


if __name__ == "__main__":
    unittest.main()
