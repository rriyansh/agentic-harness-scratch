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


def terminal_safe(text: str) -> str:
    return "".join(character if character.isprintable() else " " for character in text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, default=Path("agent-trace.jsonl"))
    parser.add_argument("--delay", type=float, default=None, help="Seconds between displayed steps (0 to 1)")
    parser.add_argument("--json", action="store_true", help="Print one machine-readable run summary")
    args = parser.parse_args()
    interactive = sys.stdout.isatty()
    delay = args.delay if args.delay is not None else (.18 if interactive else 0)
    if not math.isfinite(delay) or not 0 <= delay <= 1:
        parser.error("--delay must be between 0 and 1")

    policy = Policy(allowed_paths={"field-notes.txt"}, allowed_commands={"status"},
                    allowed_tools={"echo", "bash_mock", "file_read"},
                    timeout_s=10, max_steps=4)
    fixture_directory = Path(__file__).resolve().parent / "examples"
    agent = Agent(describe_step, build_tools(policy, fixture_directory), policy, Trace(args.trace))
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
        line = f"{prefix} | policy={step.status} | {terminal_safe(step.observation).strip()}"
        print(("\r\x1b[2K" if interactive and delay else "") + line, flush=True)

    try:
        result = agent.run("Summarize the latest project note.", on_step=None if args.json else show)
    except OSError as exc:
        parser.exit(2, f"demo: cannot complete run with trace {args.trace}: {exc.strerror or exc}\n")
    if args.json:
        print(json.dumps({
            "schema_version": 1,
            "run_id": result.run_id,
            "status": result.status,
            "steps": len(result.steps),
            "outcomes": dict(Counter(step.status for step in result.steps)),
        }, sort_keys=True))
        if result.status != "finished":
            raise SystemExit(1)
        return
    print("\nTrace summary")
    print("step  tool         outcome")
    for step in result.steps:
        tool = terminal_safe(step.tool or "finish")
        print(f"{step.index:>4}  {tool:<12} {step.status}")
    print(f"JSONL: {args.trace}")
    print(f"Result ({result.status}): {terminal_safe(result.answer or 'No final answer.')}")
    if result.status != "finished":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
