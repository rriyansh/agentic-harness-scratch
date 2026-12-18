# Release Readiness Agent

A zero-dependency, offline Python lab for understanding tool-calling agents. It shows a model decision, the permission check, and the resulting observation as separate steps. The model is a deterministic function: no API keys, network calls, shell commands, or SDKs.

## Which workflow should I run?

Start with the harness demo on `main` to see a permission decision and a local
trace. To verify a saved JSON summary against its trace, follow
[Verify an archived run](#verify-an-archived-run).

The release-packet checker integrates the gate logic from
[PR #4](https://github.com/rriyansh/release-readiness-agent/pull/4)
and the workflow described in
[PR #5](https://github.com/rriyansh/release-readiness-agent/pull/5).

## Check release evidence

~~~sh
python demo.py --packet go --json --trace agent-trace.jsonl > release-summary.json
python -m harness.verify_trace release-summary.json agent-trace.jsonl
python demo.py --packet no-go
python -m release_check --packet /path/to/reviewed-packet --json
~~~

The demo selects a bundled packet and exposes one allowlisted tool with no
arguments; the model cannot choose paths. In the standalone CLI the operator
selects a trusted directory. Evidence is read only from four bounded,
fixed-name regular files:

| File | Evidence checked |
| --- | --- |
| `release.json` | SemVer version and full candidate commit |
| `build.json` | Matching version and commit, successful status, and JUnit SHA-256 |
| `CHANGELOG.md` | One candidate-version heading with release notes |
| `tests.xml` | Matching digest, at least one passing case, no failures or errors |

JSON findings link to local basenames, SHA-256 hashes, and sizes when evidence
could be read. GO exits 0 and NO-GO exits 1; a denied or incomplete check is
NO-GO. The trace does not record raw fixture contents or findings. For newly archived
packet runs, the verifier checks ordered tool/status records and compares the
saved report's SHA-256 against the trace. Older traces without this digest still
verify their operational records only. This is a consistency check, not a
signature or proof that the original evidence was authentic.
The human-readable report includes JUnit testcase counts when available, even
when the gate fails. Disabled GoogleTest cases are included in the report's
skipped count, not as passes. The checker does not authenticate the evidence producer
or publish anything.

For example, use a Markdown version heading like `## [1.2.3]` followed by a
note such as `**Fixed:** Restore the release check.` Use the same version in
`release.json`. A fenced or indented example by itself is not a release note.

To run the standalone checker without creating your own packet, use the
bundled examples from the repository root:

~~~sh
python -m release_check --packet examples/packets/go --json
python -m release_check --packet examples/packets/no-go --json
~~~

The first command exits 0 and reports `GO`; the second exits 1 and reports
`NO-GO` with a failed tests finding. CLI usage and trace I/O errors exit 2.
Use an explicit output filename outside the packet if saving either report.

When assembling your own packet, set `release.json` and `build.json` to the
same candidate version and full Git commit. Record the SHA-256 of the exact
JUnit export from that candidate's successful build:

~~~sh
python -c "import hashlib, pathlib, sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())" examples/packets/go/tests.xml
~~~

Put that digest in `build.json` as `junit_sha256`. This hashes bytes, not the
parsed XML: reformatting the report or changing its line endings changes the
hash. Export fresh evidence for the intended build rather than adjusting a
hash just to make a stale report pass. The included GO fixture is a working
example of a consistent packet.

## Run the harness demo

Requires Python 3.10 or newer. From the repository root:

~~~sh
python demo.py
python -m unittest discover
~~~

The demo updates the active row with carriage returns and ANSI in an interactive terminal. Redirected output uses one complete line per step. Use `python demo.py --delay 0` for immediate updates or `python demo.py --trace my-run.jsonl` to choose a trace path. The default `agent-trace.jsonl` is ignored by Git and appended across invocations. If an existing nonempty file does not end with a complete trace record, the demo refuses to append and leaves it unchanged. Choose a new trace path for unrelated files or incomplete traces.

The mock model acknowledges its request, asks to run a command that the policy denies, recovers by reading an approved note, and finishes with the note. Each row shows public intent, tool, policy result and observation; the summary table shows outcomes again without the observations.

For CI or scripts, run `python demo.py --json --trace my-run.jsonl`. It prints one JSON object with the run status, step count, outcome counts, ordered tool/status records, and the run ID shared by that run’s trace records. It omits the prompt, observations and final answer. A non-finished run still exits nonzero.

### Verify an archived run

A CI job that saves the JSON summary and trace can recheck that the trace
contains the same ordered steps, outcomes and terminal status for that run:

~~~sh
python demo.py --json --trace agent-trace.jsonl > run-summary.json
python -m harness.verify_trace run-summary.json agent-trace.jsonl
~~~

Use the verifier after the run has finished writing the trace. It reads the
[JSON Lines](https://jsonlines.org/) trace one record at a time without changing
either file. It exits 0 for a match, 1 for a mismatch or a missing run, and 2
for invalid or unreadable data. It checks consistency, not authenticity or
cryptographic integrity. Archived non-packet summaries without ordered records
can still verify counts and terminal status, but cannot verify tool names.

## Architecture

~~~text
Prompt + prior observations
             |
             v
   Trusted model callable --------> Finish(answer)
             |
           Call
             v
     Registry validates schema
             |
     Permission checks and deadline
             |
     Run local, trusted built-in
             |
     Observation + JSONL event
             +--------------------> next decision
~~~

A model receives the original prompt, an immutable tuple of previous step records, and JSON-like descriptions for its allowed tools. Its public response is a `Call` with validated arguments or a `Finish` with the final answer. A denied action becomes an observation so the model can pick a permitted alternative. The loop halts at its step budget, deadline or final answer. A `Call` can carry a short public label to explain its intent; it doesn't expose internal reasoning.

## Add a tool

~~~python
from harness import Agent, Call, Field, Finish, Policy, ToolRegistry

registry = ToolRegistry()
registry.register(
    "greet", "Greet a name", {"name": Field("string")}, lambda name: f"Hello, {name}!"
)

def adapter(prompt, history, tools):
    if history:
        return Finish(history[-1].observation)
    return Call("greet", {"name": prompt}, "Greet the supplied name")

agent = Agent(adapter, registry, Policy(allowed_tools={"greet"}))
print(agent.run("Ada").answer)
~~~

The registry accepts scalar string, integer, finite number and boolean fields. Unknown arguments and missing required fields are rejected. Register only callable code you control. To use a different model, write a trusted adapter that returns these same typed objects. No scheduler, external provider or credential loader is included.

## Permission and deadline limits

- Every tool is denied by default. The mock shell only maps explicitly approved names to canned results. It can't run commands or start programs.
- File reads use an allowlist of preloaded UTF-8 fixtures. The host supplies a trusted directory before the model starts; fixture names are single basenames and symlinks aren't accepted. Aggregate fixture bytes, each input/output, and the number of steps are bounded. Runtime model requests can read only the preloaded string map.
- The deadline is checked before and after model or tool calls. A blocking trusted callback cannot be interrupted by this in-process design; it must enforce its own I/O timeout. This is not an OS sandbox or a way to execute arbitrary Python safely.
- Trace lines include a run ID, step index, tool and outcome. Prompts and arguments are not logged; observations are excluded by default. Trace writing and local fixture preparation assume a trusted host and filesystem.

Design references: [ReAct](https://github.com/ysymyth/ReAct) for decision/action/observation and [Swarm](https://github.com/openai/swarm) for a minimal tool-call loop. This implementation is original and uses no external framework.

Trace records are limited to 64 KiB after JSON encoding. An oversized record is
rejected before it is appended; leave observation recording disabled or shorten
the observation before retrying with a new run.
