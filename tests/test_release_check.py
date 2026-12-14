import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from release_check.__main__ import main
from release_check.evidence import InvalidEvidence
from release_check.gates import candidate, junit_counts
from release_check.runner import evaluate


class ReleaseCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.identity = {"version": "1.2.3", "commit": "a" * 40}
        self.write_json("release.json", self.identity)
        self.root.joinpath("CHANGELOG.md").write_text(
            "## [1.2.3] - 2026-12-14\n\n- Documented release packet inputs.\n", encoding="utf-8")
        self.junit('<testsuites tests="1"><testsuite name="unit"><testcase name="smoke"/></testsuite></testsuites>')

    def write_json(self, name, value):
        self.root.joinpath(name).write_text(json.dumps(value), encoding="utf-8")

    def junit(self, report, **overrides):
        raw = report.encode()
        self.root.joinpath("tests.xml").write_bytes(raw)
        self.write_json("build.json", {**self.identity, "status": "success",
                                      "junit_sha256": hashlib.sha256(raw).hexdigest(), **overrides})

    def statuses(self):
        report = evaluate(self.root)
        return report["decision"], {finding["gate"]: finding["status"] for finding in report["findings"]}

    def cli(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--packet", str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def test_go_report_links_hashes_and_trace(self):
        trace = self.root / "audit.jsonl"
        code, out, err = self.cli("--json", "--trace", str(trace))
        report = json.loads(out)
        self.assertEqual((code, err, report["decision"]), (0, "", "GO"))
        self.assertEqual(report["candidate"], self.identity)
        junit = next(f for f in report["findings"] if f["gate"] == "tests")
        self.assertEqual(junit["counts"]["passed"], 1)
        self.assertEqual(junit["sources"][0]["sha256"], hashlib.sha256(
            self.root.joinpath("tests.xml").read_bytes()).hexdigest())
        records = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertEqual([r["tool"] for r in records],
                         ["inspect_candidate", "inspect_build", "inspect_changelog", "inspect_tests", None])
        self.assertNotIn("observation", records[0])

    def test_missing_required_evidence_fails_closed(self):
        self.root.joinpath("release.json").unlink()
        decision, status = self.statuses()
        self.assertEqual(decision, "NO-GO")
        self.assertEqual(status, {"candidate": "missing", "build": "blocked",
                                  "changelog": "blocked", "tests": "blocked"})
        self.assertEqual(self.cli()[0], 1)

    def test_stale_evidence_causes_no_go(self):
        self.junit("<testsuite><testcase name='t'/></testsuite>", commit="b" * 40)
        self.assertEqual(self.statuses()[1]["build"], "fail")
        self.junit("<testsuite><testcase name='t'/></testsuite>", junit_sha256="0" * 64)
        self.assertEqual(self.statuses()[1]["tests"], "fail")

    def test_failed_pending_and_skipped_test_reports(self):
        for inner in ("<failure/>", "<error/>", "<skipped/>"):
            with self.subTest(outcome=inner):
                self.junit(f"<testsuite><testcase>{inner}</testcase></testsuite>")
                self.assertEqual(self.statuses()[1]["tests"], "fail")
        for status in ("failed", "pending"):
            self.junit("<testsuite><testcase/></testsuite>", status=status)
            self.assertEqual(self.statuses()[1]["build"], "fail")

    def test_junit_rejects_malformed_and_inconsistent_evidence(self):
        bad = ("<!DOCTYPE x [<!ENTITY y 'abc'>]><testsuite/>",
               "<testsuite>", "<testsuite tests='3'><testcase/></testsuite>",
               "<testsuite><custom><testcase/></custom><testcase/></testsuite>",
               "<testsuite><testcase><failure/><skipped/></testcase></testsuite>")
        for xml in bad:
            with self.subTest(xml=xml), self.assertRaises(InvalidEvidence):
                junit_counts(xml)

    def test_nested_suites_use_case_level_counts(self):
        xml = ('<testsuites tests="2" skipped="1"><testsuite tests="1"><testcase/>'
               '</testsuite><testsuite><testcase><skipped/></testcase></testsuite></testsuites>')
        self.assertEqual(junit_counts(xml), {"tests": 2, "failures": 0, "errors": 0,
                                             "skipped": 1, "passed": 1})

    def test_changelog_needs_real_exact_version_entry(self):
        for changelog in ("## 1.2.30\n- Similar version.", "## [1.2.3]\n<!-- Not a note -->",
                          "```\n## [1.2.3]\n- In a fence\n```", "## 1.2.3\n- First\n## 1.2.3\n- Duplicate"):
            with self.subTest(changelog=changelog):
                self.root.joinpath("CHANGELOG.md").write_text(changelog, encoding="utf-8")
                self.assertEqual(self.statuses()[1]["changelog"], "fail")

    def test_byte_caps_and_duplicate_json(self):
        self.root.joinpath("tests.xml").write_bytes(b" " * 524289)
        self.assertEqual(self.statuses()[1]["tests"], "invalid")
        self.root.joinpath("release.json").write_text('{"version":"1.2.3","version":"9.9.9"}')
        self.assertEqual(self.statuses()[1]["candidate"], "invalid")

    def test_semver_candidate(self):
        self.assertEqual(candidate({**self.identity, "version": "1.2.3-rc.2+ci"})[0], "1.2.3-rc.2+ci")
        for invalid in ("v1.2.3", "01.2.3", "1.2.3-rc.02", "1.2.3-beta..1"):
            with self.subTest(invalid=invalid), self.assertRaises(InvalidEvidence):
                candidate({**self.identity, "version": invalid})

    def test_symlink_is_not_evidence_and_trace_cannot_clobber_input(self):
        path = self.root / "release.json"
        content = path.read_bytes()
        with self.assertRaises(SystemExit) as result:
            self.cli("--trace", str(path))
        self.assertEqual(result.exception.code, 2)
        self.assertEqual(path.read_bytes(), content)
        other = self.root / "other.json"
        path.rename(other)
        try:
            path.symlink_to(other)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.statuses()[1]["candidate"], "invalid")


if __name__ == "__main__":
    unittest.main()
