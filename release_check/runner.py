"""Compose fixed release gates with the bounded local harness."""
from dataclasses import asdict
import json
from pathlib import Path

from harness import Agent, Call, Finish, Policy, ToolRegistry, Trace

from .evidence import load_packet
from .gates import Finding, Gates


def evaluate(packet_path: Path, trace_path: Path | None = None) -> dict:
    evidence = load_packet(packet_path)
    gates = Gates(evidence)
    registry = ToolRegistry()
    tool_names = {"inspect_" + gate for gate in Gates.order}
    for gate in Gates.order:
        registry.register("inspect_" + gate, f"Evaluate {gate} evidence", {},
                          lambda gate=gate: gates.check(gate))
    policy = Policy(allowed_tools=tool_names, max_steps=len(Gates.order) + 1, timeout_s=5)

    def plan(prompt, history, tools):
        if len(history) == len(Gates.order):
            return Finish("Finished checking evidence")
        gate = Gates.order[len(history)]
        return Call("inspect_" + gate, {}, f"Evaluate {gate} evidence")

    agent = Agent(plan, registry, policy, Trace(trace_path) if trace_path is not None else None)
    result = agent.run("Check the supplied release packet.")
    return build_report(gates, completed=result.status == "finished")


def build_report(gates: Gates, *, completed: bool) -> dict:
    findings = list(gates.results.values())
    if not completed or len(findings) != len(Gates.order):
        findings.append(Finding("harness", "invalid", "Release evaluation did not complete.",
                                "Run the check again and inspect the operational trace.", ()))
    go = (completed and len(findings) == len(Gates.order)
          and all(finding.status == "pass" for finding in findings))
    identity = gates.identity
    return {"schema_version": 1, "decision": "GO" if go else "NO-GO",
            "candidate": {"version": identity[0], "commit": identity[1]} if identity else None,
            "findings": [asdict(finding) for finding in findings]}


def register_packet_check(registry: ToolRegistry, approved_root: Path) -> None:
    """Bind a zero-argument, read-only tool to one host-selected packet directory."""
    root = approved_root.resolve()

    def check() -> str:
        gates = Gates(load_packet(root))
        for gate in Gates.order:
            gates.check(gate)
        return json.dumps(build_report(gates, completed=True), separators=(",", ":"))

    registry.register("release_packet_check", "Verify the preselected release packet.", {}, check)
