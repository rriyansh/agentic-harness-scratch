import hashlib
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from release_check.__main__ import main
from release_check.evidence import InvalidEvidence
from release_check.gates import candidate, changelog_gate, junit_counts
from release_check.runner import evaluate, register_packet_check
from harness import Policy, PolicyError, ToolRegistry
from harness.sandbox import Deadline


class ReleaseCheckTests(unittest.TestCase):
    def test_changelog_keeps_comment_examples_inside_code_fences_literal(self):
        example = "## [1.2.3]\n```html\n<!-- comment example\n```\n- Render updated examples.\n"
        self.assertTrue(changelog_gate(example, "1.2.3"))
        self.assertFalse(changelog_gate(example.replace("- Render updated examples.\n", ""), "1.2.3"))
        with self.assertRaisesRegex(InvalidEvidence, "unclosed HTML comment"):
            changelog_gate(example + "<!-- unfinished prose comment\n", "1.2.3")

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

    def test_registry_denies_unapproved_tool_and_path_arguments(self):
        registry = ToolRegistry()
        register_packet_check(registry, self.root)
        deadline = Deadline(5, lambda: 0)
        tool = "release_packet_check"
        denied = Policy()
        allowed = Policy(allowed_tools={tool}, max_bytes=8192)
        self.assertFalse(registry.list(denied))
        with self.assertRaisesRegex(PolicyError, "tool denied"):
            registry.execute(tool, {}, denied, deadline)
        with self.assertRaises(PolicyError):
            registry.execute(tool, {"path": "../private"}, allowed, deadline)
        report = json.loads(registry.execute(tool, {}, allowed, deadline))
        self.assertEqual(report["decision"], "GO")

    def test_packet_demo_and_ordered_trace_verification(self):
        root = Path(__file__).resolve().parents[1]
        trace = self.root / "run.jsonl"
        summary = self.root / "run.json"

        def run(*args):
            return subprocess.run([sys.executable, *args], cwd=root,
                                  capture_output=True, text=True, timeout=15)

        for mode, code, decision in (("go", 0, "GO"), ("no-go", 1, "NO-GO")):
            result = run("demo.py", "--packet", mode, "--json", "--trace", str(trace))
            self.assertEqual(result.returncode, code, result.stderr)
            summary.write_text(result.stdout, encoding="utf-8")
            self.assertEqual(json.loads(result.stdout)["release_report"]["decision"], decision)
            verify = run("-m", "harness.verify_trace", str(summary), str(trace))
            self.assertEqual(verify.returncode, 0, verify.stderr)

        events = [json.loads(line) for line in trace.read_text().splitlines()]
        self.assertTrue(all("observation" not in event for event in events))
        events[-2]["tool"] = "echo"
        trace.write_text("".join(json.dumps(event) + "\n" for event in events))
        verify = run("-m", "harness.verify_trace", str(summary), str(trace))
        self.assertEqual(verify.returncode, 1, verify.stderr)
        self.assertIn("trace tool or status", verify.stderr)

    def test_packet_archive_verifier_rejects_changed_report_contents(self):
        root = Path(__file__).resolve().parents[1]
        trace = self.root / "bound.jsonl"
        summary_path = self.root / "bound.json"

        def run(*args):
            return subprocess.run([sys.executable, *args], cwd=root,
                                  capture_output=True, text=True, timeout=15)

        original = run("demo.py", "--packet", "no-go", "--json", "--trace", str(trace))
        self.assertEqual(original.returncode, 1, original.stderr)
        summary_path.write_text(original.stdout, encoding="utf-8")
        self.assertEqual(run("-m", "harness.verify_trace", str(summary_path), str(trace)).returncode, 0)
        events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
        self.assertIn("release_report_sha256", events[0])
        self.assertNotIn("observation", events[0])
        for changed_field in ("decision", "finding", "omitted"):
            with self.subTest(changed_field=changed_field):
                summary = json.loads(original.stdout)
                if changed_field == "decision":
                    summary["release_report"]["decision"] = "GO"
                elif changed_field == "finding":
                    summary["release_report"]["findings"][0]["detail"] = "Different evidence"
                else:
                    del summary["release_report"]
                summary_path.write_text(json.dumps(summary), encoding="utf-8")
                verify = run("-m", "harness.verify_trace", str(summary_path), str(trace))
                self.assertEqual(verify.returncode, 1, verify.stderr)
                self.assertIn("release report differs", verify.stderr)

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

    def test_human_no_go_report_includes_junit_counts(self):
        self.junit('<testsuite><testcase name="passes"/><testcase name="fails">'
                   '<failure/></testcase><testcase name="skips"><skipped/></testcase></testsuite>')
        code, out, err = self.cli()
        self.assertEqual((code, err), (1, ""))
        self.assertIn("JUnit: 3 total, 1 passed, 1 failed, 0 errors, 1 skipped.", out)
        self.assertIn("Fix failing tests", out)

    def test_standalone_cli_keeps_json_report_when_gate_fails(self):
        checkout = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "-m", "release_check", "--packet", "examples/packets/no-go", "--json"],
            cwd=checkout, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual((result.returncode, result.stderr), (1, ""))
        report = json.loads(result.stdout)
        self.assertEqual(report["decision"], "NO-GO")
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(
            next(item for item in report["findings"] if item["gate"] == "tests")["status"],
            "fail",
        )

    def test_standalone_cli_explains_an_interrupted_trace(self):
        trace = self.root / "interrupted.jsonl"
        raw = b'{"run_id":"interrupted"'
        trace.write_bytes(raw)
        code, out, err = self.cli("--trace", str(trace), "--json")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("existing trace does not end with a newline; choose a new trace path", err)
        self.assertEqual(trace.read_bytes(), raw)

    def test_packet_flag_requires_an_existing_directory(self):
        existing_file = self.root / "release.json"
        for path in (existing_file, self.root / "does-not-exist"):
            with self.subTest(path=path.name), redirect_stderr(StringIO()) as error:
                with self.assertRaises(SystemExit) as result:
                    main(["--packet", str(path), "--json"])
                self.assertEqual(result.exception.code, 2)
                self.assertIn("--packet must be an existing directory", error.getvalue())

    def test_cyclic_symlink_is_an_operational_error_not_a_no_go(self):
        checkout = Path(__file__).resolve().parents[1]
        loop = self.root / "loop"
        try:
            loop.symlink_to(loop.name)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        for invocation in (
            ["-m", "release_check", "--packet", str(loop)],
            ["-m", "release_check", "--packet", str(self.root), "--trace", str(loop)],
            ["demo.py", "--trace", str(loop)],
        ):
            with self.subTest(invocation=invocation):
                result = subprocess.run(
                    [sys.executable, *invocation, "--json"], cwd=checkout,
                    text=True, capture_output=True, timeout=15,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("symbolic link loop", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse(result.stdout)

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
               "<testsuite><testcase><failure/><skipped/></testcase></testsuite>",
               "<testsuite><testcase><custom><failure/></custom></testcase></testsuite>")
        for xml in bad:
            with self.subTest(xml=xml), self.assertRaises(InvalidEvidence):
                junit_counts(xml)

    def test_junit_accepts_declaration_words_as_captured_log_text(self):
        self.junit(
            '<testsuite><testcase name="html render"/>'
            '<system-out><![CDATA[Rendered <!DOCTYPE html> in a test log.]]></system-out>'
            '<!-- literal <!ENTITY text from a test description -->'
            '</testsuite>'
        )
        code, out, err = self.cli("--json")
        self.assertEqual((code, err, json.loads(out)["decision"]), (0, "", "GO"))

    def test_gtest_disabled_cases_do_not_count_as_passing(self):
        disabled = '<testcase name="DISABLED_check" status="notrun" result="suppressed"/>'
        passing = '<testcase name="check" status="run" result="completed"/>'
        ordinary_skip = '<testcase name="skipped"><skipped/></testcase>'
        for cases, tests, skipped, expected in (
            (disabled, 1, 0, 1),
            (disabled + ordinary_skip + passing, 3, 1, 0),
        ):
            with self.subTest(tests=tests):
                self.junit(f'<testsuites tests="{tests}" disabled="1">'
                           f'<testsuite tests="{tests}" disabled="1" skipped="{skipped}">'
                           f'{cases}</testsuite></testsuites>')
                code, out, err = self.cli("--json")
                self.assertEqual((code, err), (expected, ""))
                report = json.loads(out)
                self.assertEqual(report["decision"], "NO-GO" if expected else "GO")
                finding = next(item for item in report["findings"] if item["gate"] == "tests")
                self.assertEqual(finding["counts"]["passed"], tests - skipped - 1)
                self.assertEqual(finding["counts"]["skipped"], skipped + 1)

    def test_nested_suites_use_case_level_counts(self):
        xml = ('<testsuites tests="2" skipped="1"><testsuite tests="1"><testcase/>'
               '</testsuite><testsuite><testcase><skipped/></testcase></testsuite></testsuites>')
        self.assertEqual(junit_counts(xml), {"tests": 2, "failures": 0, "errors": 0,
                                             "skipped": 1, "passed": 1})

    def test_changelog_accepts_prose_in_non_latin_scripts(self):
        for note in ("修复发布检查。", "सत्यापन में सुधार।"):
            with self.subTest(note=note):
                self.root.joinpath("CHANGELOG.md").write_text(
                    f"## [1.2.3]\n\n{note}\n", encoding="utf-8",
                )
                self.assertEqual(self.statuses()[1]["changelog"], "pass")

    def test_changelog_accepts_emphasized_notes_but_not_emphasized_setext_headings(self):
        changelog = self.root / "CHANGELOG.md"
        for prose in ("**Fixed:** Restore pending releases.", "_Updated:_ clarified evidence."):
            with self.subTest(prose=prose):
                changelog.write_text(f"## [1.2.3]\n\n{prose}\n", encoding="utf-8")
                self.assertEqual(self.statuses()[1]["changelog"], "pass")
        changelog.write_text("## [1.2.3]\n\n**Different release**\n---------------------\n", encoding="utf-8")
        self.assertEqual(self.statuses()[1]["changelog"], "fail")

    def test_changelog_needs_real_exact_version_entry(self):
        for changelog in ("## 1.2.30\n- Similar version.", "## [1.2.3]\n<!-- Not a note -->",
                          "```\n## [1.2.3]\n- In a fence\n```", "## 1.2.3\n- First\n## 1.2.3\n- Duplicate"):
            with self.subTest(changelog=changelog):
                self.root.joinpath("CHANGELOG.md").write_text(changelog, encoding="utf-8")
                self.assertEqual(self.statuses()[1]["changelog"], "fail")

    def test_changelog_closes_fences_only_on_unadorned_matching_markers(self):
        for fence in ("```", "~~~"):
            for alleged_end in (fence + "python", fence[:2]):
                with self.subTest(fence=fence, alleged_end=alleged_end):
                    changelog = self.root / "CHANGELOG.md"
                    opening = f"{fence}text\n{alleged_end}\n"
                    entry = "## [1.2.3]\n- Candidate notes.\n"
                    closing = f"{fence + fence[0]}  \t\n"
                    changelog.write_text(opening + entry + closing, encoding="utf-8")
                    code, out, err = self.cli("--json")
                    self.assertEqual((code, err, json.loads(out)["decision"]), (1, "", "NO-GO"))
                    changelog.write_text(opening + closing + entry, encoding="utf-8")
                    code, out, err = self.cli("--json")
                    self.assertEqual((code, err, json.loads(out)["decision"]), (0, "", "GO"))

    def test_empty_atx_heading_ends_candidate_release_section(self):
        for heading in ("#", "##"):
            with self.subTest(heading=heading):
                (self.root / "CHANGELOG.md").write_text(
                    f"## [1.2.3]\n{heading}\n- Notes for the next section.\n", encoding="utf-8",
                )
                self.assertEqual(self.statuses()[1]["changelog"], "fail")

    def test_changelog_uses_valid_heading_closers_and_setext_boundaries(self):
        bodies = (
            ("## [1.2.3]###\n- Notes.\n", 1),
            ("## [1.2.3] ###\n- Notes.\n", 0),
            ("## [1.2.3]\n\nOther release\n-------------\n- Unrelated.\n", 1),
            ("## [1.2.3]\n\nOther\nrelease\n=============\n- Unrelated.\n", 1),
            ("## [1.2.3]\n\nActual notes.\n\nOther release\n-------------\n", 0),
            ("## [1.2.3]\n\nActual notes.\n", 0),
        )
        for body, expected in bodies:
            with self.subTest(body=body):
                (self.root / "CHANGELOG.md").write_text(body, encoding="utf-8")
                code, out, err = self.cli("--json")
                self.assertEqual((code, err), (expected, ""))
                self.assertEqual(json.loads(out)["decision"], "NO-GO" if expected else "GO")

    def test_changelog_does_not_count_indented_example_code_as_notes(self):
        for indent in ("    ", "\t", "  \t"):
            with self.subTest(indent=indent):
                changelog = self.root / "CHANGELOG.md"
                example = f"## [1.2.3]\n\n{indent}pip install package==1.2.3\n"
                changelog.write_text(example, encoding="utf-8")
                code, out, err = self.cli("--json")
                self.assertEqual((code, err, json.loads(out)["decision"]), (1, "", "NO-GO"))
                changelog.write_text(example + "\n   Added the new check.\n", encoding="utf-8")
                code, out, err = self.cli("--json")
                self.assertEqual((code, err, json.loads(out)["decision"]), (0, "", "GO"))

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
