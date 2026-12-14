# Release Readiness Agent

**Decide GO or NO-GO from a local release evidence packet before tagging or publishing.** Release Readiness Agent links a version, a build result, a changelog entry and a JUnit report into one checkable review. It runs offline with Python's standard library, shows how each decision was reached and never publishes anything.

~~~sh
python -m release_check --packet examples/packets/go
python -m release_check --packet examples/packets/no-go --json
python -m unittest discover
~~~

Requires Python 3.10+. The second example intentionally exits with code 1. Use `--json` to save the structured report, and `--trace readiness.jsonl` to append an operational trace.

| Evidence in your packet | GO requirement |
| --- | --- |
| `release.json` | A valid SemVer `version` and full, lowercase Git `commit` SHA (40 or 64 hex characters). |
| `build.json` | The same `version` and `commit`, a `status` of `success`, and the lowercase SHA-256 of the exact exported `tests.xml` bytes as `junit_sha256`. `failed` and `pending` are valid statuses and always block GO. |
| `CHANGELOG.md` | Exactly one matching level-two heading such as `## [1.2.3] - 2026-12-14`, followed by a nonempty release note. |
| `tests.xml` | Standard JUnit `testsuite` or `testsuites`, one or more passed cases, no failures or errors. Skips are allowed if another test passed. Declared totals, when supplied, must match testcase evidence. |

Export the build result and JUnit file from the **same CI run**. It is the producer’s responsibility to bind those files to the candidate commit in its build record. Hash the raw JUnit export (including its line endings), not a reformatted copy:

~~~sh
python -c "import hashlib,pathlib; print(hashlib.sha256(pathlib.Path('tests.xml').read_bytes()).hexdigest())"
~~~

The digest ties the report bytes to the supplied build record. This tool does **not** authenticate artifact producers, validate signatures, confirm that the Git commit exists, or prove deployment safety. Use CI provenance, signing or artifact attestations for those properties.

### Report and exit status

`0` means every gate passed. `1` is NO-GO for missing, invalid, mismatched, blocked or unsuccessful evidence. `2` means a CLI usage or I/O error. A report contains the candidate, each gate’s status and remediation, and packet-relative filenames with content hashes for the inspected sources where readable.

The four files are read by fixed names. File-size limits are 4 KiB (release JSON), 8 KiB (build JSON), 128 KiB (changelog) and 512 KiB (JUnit). Symlink inputs, duplicate JSON keys, invalid UTF-8, DTD/entity declarations and malformed or contradictory JUnit reports are rejected. Use a trusted packet directory and trace directory on the local filesystem. The trace records tool outcomes and omits evidence contents by default; it is not a signed audit log.

### How it differs

Use [`gh pr checks`](https://cli.github.com/manual/gh_pr_checks) to see a pull request’s current GitHub Actions check status. Use [JUnit Triage](https://github.com/rriyansh/junit-triage) to compare current and baseline test results. Release Readiness Agent instead checks a **single self-contained release packet** locally, including how its version, build, changelog and test report agree. It does not fetch PR checks or compute test deltas.

### Original learning demo

~~~sh
python demo.py
~~~

The original three-tool walkthrough remains in the repository. It shows an allowed echo, a denied mock command, a bounded fixture read, and a final answer. The release checker reuses the same tool registry and trace rather than introducing a hosted model or a shell runner. See [the original agent-loop guide](docs/agent-loop.md) for setup, architecture and how to add safe local tools.

### Repository rename and discovery

If your clone still points at `agentic-harness-scratch` after the repository is renamed, update its remote:

~~~sh
git remote set-url origin https://github.com/rriyansh/release-readiness-agent.git
~~~

Suggested repository topics: `release-engineering`, `release-readiness`, `ci-cd`, `junit`, `python`, `developer-tools`.
