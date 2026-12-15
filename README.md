# Release Readiness Agent

A zero-dependency, offline Python lab for understanding tool-calling agents. It shows a model decision, the permission check, and the resulting observation as separate steps. The model is a deterministic function: no API keys, network calls, shell commands, or SDKs.

## Which workflow should I run?

The default branch contains the offline harness demo below. The optional release-packet checker uses that harness but is not on `main` yet. In a fresh `main` clone, fetch [PR #5](https://github.com/rriyansh/release-readiness-agent/pull/5) and restore only its checker and fixtures from the pinned revision. Keep the harness from `main`; checking out the packet revision by itself will not run the demo.

~~~sh
git fetch origin refs/pull/5/head
git restore --source=8c031c37445224116410ec1a7d0b0c193f13d9f6 -- release_check examples/packets
python -m release_check --packet examples/packets/go
python -m release_check --packet examples/packets/no-go --json
~~~

The failing fixture intentionally exits with code 1. A GO result means the supplied packet passes its consistency checks; it is not a deployment, an artifact signature check, or a substitute for release approval.

## Run the harness demo

Requires Python 3.10 or newer. From the repository root:

~~~sh
python demo.py
python -m unittest discover
~~~

The demo updates the active row with carriage returns and ANSI in an interactive terminal. Redirected output uses one complete line per step. Use `python demo.py --delay 0` for immediate updates or `python demo.py --trace my-run.jsonl` to choose a trace path. The default `agent-trace.jsonl` is ignored by Git and appended across invocations. If an existing trace lacks a trailing newline, the demo refuses to append and leaves it unchanged. Choose a new trace path so an incomplete last record is not joined to a new one.

The mock model acknowledges its request, asks to run a command that the policy denies, recovers by reading an approved note, and finishes with the note. Each row shows public intent, tool, policy result and observation; the summary table shows outcomes again without the observations.

For CI or scripts, run `python demo.py --json --trace my-run.jsonl`. It prints one JSON object with the run status, step count, outcome counts and the run ID shared by that run’s trace records. It omits the prompt, observations and final answer. A non-finished run still exits nonzero.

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
cryptographic integrity.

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
