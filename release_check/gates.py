"""Parse and evaluate the four evidence gates."""
from dataclasses import dataclass
import re
from xml.etree import ElementTree as ET

from .evidence import InvalidEvidence, Source, read_object


_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
                      r"(?:-([\da-zA-Z-]+(?:\.[\da-zA-Z-]+)*))?"
                      r"(?:\+[\da-zA-Z-]+(?:\.[\da-zA-Z-]+)*)?\Z", re.ASCII)
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_TAG = re.compile(r"\A##\s+(?:\[([^\]]+)\]|(\S+))(?:\s+-\s+[0-9]{4}-[0-9]{2}-[0-9]{2})?(?:[ \t]+#+)?[ \t]*\Z")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_SETEXT = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_PROSE = re.compile(r"^ {0,3}(?:(?:\*{1,3}|_{1,3})(?=[^\W_]))?[^\W_]")
_TALLY = ("tests", "failures", "errors", "skipped", "disabled")


@dataclass(frozen=True)
class Finding:
    gate: str
    status: str
    detail: str
    remediation: str | None
    sources: tuple[dict, ...]
    counts: dict | None = None


def _match(value: object, pattern: re.Pattern) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def candidate(data: dict) -> tuple[str, str]:
    version, commit = data.get("version"), data.get("commit")
    if not isinstance(version, str) or len(version) > 128 or not (match := _VERSION.fullmatch(version)):
        raise InvalidEvidence("version must be a valid SemVer string")
    parts = (match.group(1) or "").split(".")
    if any(part.isdecimal() and len(part) > 1 and part.startswith("0") for part in parts):
        raise InvalidEvidence("numeric prerelease identifiers cannot have leading zeroes")
    if not _match(commit, _COMMIT):
        raise InvalidEvidence("commit must be a full lowercase 40- or 64-character Git hash")
    return version, commit


def changelog_gate(text: str, version: str) -> bool:
    """Require one version heading with at least one nonempty content line."""
    comment = False
    fence = None
    matched = 0
    in_release = False
    notes = False
    pending_prose = False
    for line in text.splitlines():
        if fence:
            marker = _FENCE.match(line)
            # Closing fences may be longer, but cannot contain trailing text.
            if (marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
                    and not marker[2].strip(" \t")):
                fence = None
            continue
        if not comment:
            marker = _FENCE.match(line)
            if marker and (marker[1][0] == "~" or "`" not in marker[2]):
                notes |= pending_prose
                pending_prose = False
                fence = marker[1]
                continue
        parts = []
        while line:
            if comment:
                _, end, line = line.partition("-->")
                if not end:
                    break
                comment = False
            else:
                before, opening, line = line.partition("<!--")
                parts.append(before)
                comment = bool(opening)
        line = "".join(parts)
        marker = _FENCE.match(line)
        if comment:
            continue
        if marker and (marker[1][0] == "~" or "`" not in marker[2]):
            notes |= pending_prose
            pending_prose = False
            fence = marker[1]
            continue
        if not pending_prose and re.match(r"^(?: {4}| {0,3}\t)", line):
            # An indented code block cannot satisfy the release-note gate.
            continue
        if re.match(r"^ {0,3}#{1,2}(?:[ \t]|$)", line):
            notes |= pending_prose
            pending_prose = False
            heading = _TAG.fullmatch(line.strip())
            in_release = heading is not None and (heading[1] or heading[2]) == version
            if in_release:
                matched += 1
        elif in_release and _SETEXT.fullmatch(line) and pending_prose:
            # The preceding prose belongs to another heading, not our release.
            pending_prose = False
            in_release = False
        elif in_release and _PROSE.match(line):
            pending_prose = True
        else:
            notes |= pending_prose
            pending_prose = False
            if in_release and re.match(r"^\s*(?:(?:[-*+]\s+|[0-9]+\.\s+)\S|[^\W_])", line):
                notes = True
    if comment:
        raise InvalidEvidence("changelog contains an unclosed HTML comment")
    return matched == 1 and (notes or pending_prose)


class _JUnitTreeBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        # Reject an actual declaration, not characters printed in a captured log.
        raise InvalidEvidence("DTD and entity declarations are not accepted")


def junit_counts(text: str) -> dict[str, int]:
    try:
        root = ET.fromstring(text, parser=ET.XMLParser(target=_JUnitTreeBuilder()))
    except InvalidEvidence:
        raise
    except (ET.ParseError, ValueError, UnicodeError) as exc:
        raise InvalidEvidence("malformed JUnit XML") from exc

    def tag(node):
        return node.tag.rsplit("}", 1)[-1]

    def walk(node, depth):
        if depth > 32:
            raise InvalidEvidence("JUnit suites exceed nesting limit of 32")
        if tag(node) not in ("testsuite", "testsuites"):
            raise InvalidEvidence("expected a JUnit testsuite or testsuites root")
        totals = dict.fromkeys(_TALLY, 0)
        for part in node:
            kind = tag(part)
            if kind in ("testsuite", "testsuites"):
                for key, count in walk(part, depth + 1).items():
                    totals[key] += count
            elif kind == "testcase":
                evidence_tags = {"testcase", "testsuite", "testsuites", "failure", "error", "skipped"}
                outcomes = []
                for child in part:
                    kind = tag(child)
                    if kind in {"failure", "error", "skipped"}:
                        outcomes.append(kind)
                    elif kind in evidence_tags:
                        raise InvalidEvidence("JUnit testcase contains a nested test or suite")
                    if any(descendant is not child and tag(descendant) in evidence_tags
                           for descendant in child.iter()):
                        raise InvalidEvidence("JUnit outcome or test is hidden inside a testcase child")
                # GoogleTest emits disabled cases without a <skipped/> child.
                disabled = (part.get("status") == "notrun" or part.get("result") == "suppressed")
                if len(outcomes) > 1 or (disabled and outcomes):
                    raise InvalidEvidence("JUnit testcase has conflicting outcomes")
                totals["tests"] += 1
                if disabled:
                    totals["disabled"] += 1
                elif outcomes:
                    totals[{"failure": "failures", "error": "errors", "skipped": "skipped"}[outcomes[0]]] += 1
            elif any(tag(child) in ("testcase", "testsuite", "testsuites", "failure", "error", "skipped")
                     for child in part.iter()):
                raise InvalidEvidence("JUnit test evidence is outside a supported container")
        for key, count in totals.items():
            declared = node.get(key)
            if declared is not None:
                if not re.fullmatch(r"[0-9]{1,9}", declared) or int(declared) != count:
                    raise InvalidEvidence(f"JUnit {key} counter does not match testcase evidence")
        return totals

    result = walk(root, 1)
    # Keep the public report schema: skipped includes disabled cases.
    result["skipped"] += result.pop("disabled")
    result["passed"] = result["tests"] - result["failures"] - result["errors"] - result["skipped"]
    return result


class Gates:
    order = ("candidate", "build", "changelog", "tests")

    def __init__(self, packet: dict[str, Source]):
        self.packet = packet
        self.results: dict[str, Finding] = {}
        self.identity: tuple[str, str] | None = None
        self.build_record: dict | None = None

    def _finding(self, gate, status, detail, remedy, *names, counts=None):
        return Finding(gate, status, detail, remedy, tuple(self.packet[name].link() for name in names), counts)

    def check(self, gate):
        if gate not in self.order or gate in self.results:
            raise ValueError("unknown or already evaluated gate")
        source_names, remedy = {
            "candidate": (("release.json",), "Write release.json with the candidate version and full commit SHA."),
            "build": (("build.json", "release.json"), "Capture a successful build for this exact candidate."),
            "changelog": (("CHANGELOG.md", "release.json"), "Add one heading and a release note for the candidate version."),
            "tests": (("tests.xml", "build.json"), "Export fresh JUnit XML from the candidate build and record its SHA-256."),
        }[gate]
        primary = self.packet[source_names[0]]
        if primary.problem:
            status = "missing" if primary.problem == "missing" else "invalid"
            outcome = self._finding(gate, status, f"{primary.name}: {primary.problem}", remedy, *source_names)
        else:
            try:
                status, detail, counts = getattr(self, "_" + gate)(primary.content)
            except InvalidEvidence as exc:
                status, detail, counts = "invalid", str(exc), None
            if gate == "tests" and status == "fail" and counts and (counts["failures"]
                    or counts["errors"] or not counts["passed"]) and "digest differs" not in detail:
                remedy = "Fix failing tests or add a passing test, rerun CI, and export new evidence."
            outcome = self._finding(gate, status, detail, None if status == "pass" else remedy,
                                    *source_names, counts=counts)
        self.results[gate] = outcome
        return outcome.status

    def _candidate(self, text):
        self.identity = candidate(read_object(text))
        return "pass", "Release version and commit are valid.", None

    def _build(self, text):
        parsed = read_object(text)
        identity = candidate(parsed)
        status = parsed.get("status")
        if status not in ("success", "failed", "pending"):
            raise InvalidEvidence("build status must be success, failed or pending")
        if not _match(parsed.get("junit_sha256"), _DIGEST):
            raise InvalidEvidence("build must record the SHA-256 of tests.xml")
        if self.identity is None:
            return "blocked", "Build cannot be matched without a valid release candidate.", None
        if identity != self.identity:
            return "fail", "Build version or commit differs from the release candidate.", None
        if status != "success":
            return "fail", f"Candidate build status is {status}.", None
        self.build_record = parsed
        return "pass", "A successful build matches the version and commit.", None

    def _changelog(self, text):
        if self.identity is None:
            return "blocked", "Changelog cannot be matched without a valid release version.", None
        if not changelog_gate(text, self.identity[0]):
            return "fail", "Expected one candidate-version heading followed by a release note.", None
        return "pass", "Candidate version has a nonempty changelog entry.", None

    def _tests(self, text):
        counts = junit_counts(text)
        if self.build_record is None:
            return "blocked", "JUnit results cannot be linked to a successful candidate build.", counts
        if self.packet["tests.xml"].sha256 != self.build_record["junit_sha256"]:
            return "fail", "JUnit digest differs from the candidate build record.", counts
        if counts["failures"] or counts["errors"] or not counts["passed"]:
            return "fail", "Need at least one passed testcase and no failures or errors.", counts
        return "pass", "Has passed testcases and no failures or errors; JUnit digest matches.", counts
