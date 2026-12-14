"""Three bounded examples; none launch a process or touch the network."""
from pathlib import Path

from harness import Field, Policy, PolicyError, ToolRegistry


def build_tools(policy: Policy, fixture_directory: Path) -> ToolRegistry:
    fixtures = policy.read_fixtures(fixture_directory)
    registry = ToolRegistry()

    def echo(text: str) -> str:
        return text

    def file_read(path: str) -> str:
        if path not in fixtures:
            raise PolicyError("fixture path denied")
        return fixtures[path]

    def bash_mock(command: str) -> str:
        policy.check_command(command)
        responses = {"status": "Mock worker is ready.", "version": "Mock shell v1."}
        if command not in responses:
            raise PolicyError("unknown mock command")
        return responses[command]

    registry.register("echo", "Return the input text unchanged.", {"text": Field("string")}, echo)
    registry.register("file_read", "Read one preloaded fixture.", {"path": Field("string")}, file_read)
    registry.register("bash_mock", "Return a canned command result.", {"command": Field("string")}, bash_mock)
    return registry
