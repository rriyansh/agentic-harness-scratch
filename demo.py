"""Run the dashboard with Python 3.10+; no credentials or dependencies required."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys
import time

from examples.sample_tools import build_tools
from harness import Agent, Call, Finish, Policy, Step, Trace
from harness.trace import validate_trace_path
from release_check.evidence import LIMITS
from release_check.runner import register_packet_check


def describe_step(prompt: str, history: tuple[Step, ...], available: tuple[dict, ...]) -> Call | Finish:
    if len(history) == 0:
        return Call("echo", {"text": prompt}, "Confirm request")
    if len(history) == 1:
        return Call("bash_mock", {"command": "deploy"}, "Check whether deployment is allowed")
    if len(history) == 2:
        return Call("file_read", {"path": "field-notes.txt"}, "Read the approved project note")
    note = next((step.observation.strip() for step in reversed(history)
                 if step.tool == "file_read" and step.status == "allowed"), "No note available.")
    return Finish(note)


def packet_plan(prompt: str, history: tuple[Step, ...], available: tuple[dict, ...]) -> Call | Finish:
    if not history:
        return Call("release_packet_check", {}, "Check local release evidence")
    return Finish("Release evidence check complete")


def terminal_safe(text: str) -> str:
    return "".join(character if character.isprintable() else " " for character in text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, default=Path("agent-trace.jsonl"))
    parser.add_argument("--delay", type=float, default=None, help="Seconds between displayed steps (0 to 1)")
    parser.add_argument("--json", action="store_true", help="Print one machine-readable run summary")
    parser.add_argument("--packet", choices=("go", "no-go"), help="Check an approved release packet fixture")
    args = parser.parse_args()
    interactive = sys.stdout.isatty()
    delay = args.delay if args.delay is not None else (.18 if interactive else 0)
    if not math.isfinite(delay) or not 0 <= delay <= 1:
        parser.error("--delay must be between 0 and 1")

    policy = Policy(allowed_paths={"field-notes.txt"}, allowed_commands={"status"},
                    allowed_tools={"echo", "bash_mock", "file_read"},
                    timeout_s=10, max_steps=4)
    fixture_directory = Path(__file__).resolve().parent / "examples"
    inputs = [fixture_directory / "field-notes.txt"]
    inputs.extend(fixture_directory / "packets" / packet / name
                  for packet in ("go", "no-go") for name in LIMITS)
    try:
        validate_trace_path(args.trace, inputs)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    if args.packet:
        policy = Policy(allowed_tools={"release_packet_check"}, timeout_s=10, max_steps=2, max_bytes=8192)
    registry = build_tools(policy, fixture_directory)
    if args.packet:
        register_packet_check(registry, fixture_directory / "packets" / args.packet)
    trace = Trace(args.trace, include_release_report_digest=bool(args.packet))
    agent = Agent(packet_plan if args.packet else describe_step, registry, policy, trace)
    if not args.json:
        print("Agent harness | deterministic, local demo", flush=True)

    def show(step: Step) -> None:
        tool = terminal_safe(step.tool or "(finish)")
        label = terminal_safe(step.label)
        prefix = f"[{step.index:02}/{policy.max_steps:02}] {label} | tool={tool}"
        if interactive and delay:
            print("\r\x1b[2K" + prefix + " | observing", end="", flush=True)
        if delay:
            time.sleep(delay)
        observation = "" if args.packet else terminal_safe(step.observation).strip()
        line = f"{prefix} | policy={step.status} | {observation}"
        print(("\r\x1b[2K" if interactive and delay else "") + line, flush=True)

    try:
        result = agent.run("Check the approved release packet." if args.packet else "Summarize the latest project note.", on_step=None if args.json else show)
    except OSError as exc:
        parser.exit(2, f"demo: cannot complete run with trace {args.trace}: {exc.strerror or exc}\n")
    report = None
    if args.packet:
        gate_step = result.steps[0]
        if result.status == "finished" and gate_step.status == "allowed":
            report = json.loads(gate_step.observation)
        else:
            report = {"decision": "NO-GO", "findings": [{
                "gate": "harness", "status": "invalid", "detail": "Evidence check did not complete."}]}
    if args.json:
        summary = {
            "schema_version": 1,
            "run_id": result.run_id,
            "status": result.status,
            "steps": len(result.steps),
            "outcomes": dict(Counter(step.status for step in result.steps)),
            "step_records": [{"tool": step.tool, "status": step.status} for step in result.steps],
        }
        if report is not None:
            summary["release_report"] = report
        print(json.dumps(summary, sort_keys=True))
        if result.status != "finished" or (report is not None and report["decision"] != "GO"):
            raise SystemExit(1)
        return
    print("\nTrace summary")
    print("step  tool         outcome")
    for step in result.steps:
        tool = terminal_safe(step.tool or "finish")
        print(f"{step.index:>4}  {tool:<12} {step.status}")
    print(f"JSONL: {args.trace}")
    print(f"Result ({result.status}): {terminal_safe(result.answer or 'No final answer.')}")
    if report is not None:
        print(json.dumps(report, indent=2))
    if result.status != "finished" or (report is not None and report["decision"] != "GO"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
