from pathlib import Path
import json
import tempfile
import unittest

from examples.sample_tools import build_tools
from harness import Agent, Call, Field, Finish, Policy, PolicyError, ToolRegistry, Trace
from harness.sandbox import Deadline


class HarnessTests(unittest.TestCase):
    def test_registration_and_strict_schema(self):
        registry = ToolRegistry()
        registry.register("say", "Return text", {"text": Field("string")}, lambda text: text)
        policy = Policy(allowed_tools={"say"})
        deadline = Deadline(10, lambda: 0)
        schema, = registry.list(policy)
        self.assertEqual(schema["parameters"]["required"], ["text"])
        self.assertFalse(schema["parameters"]["additionalProperties"])
        self.assertEqual(registry.list(Policy()), ())
        self.assertEqual(registry.execute("say", {"text": "hello"}, policy, deadline), "hello")
        for bad_arguments in ({}, {"text": 1}, {"text": "a", "extra": 0}):
            with self.subTest(arguments=bad_arguments), self.assertRaises(PolicyError):
                registry.execute("say", bad_arguments, policy, deadline)
        with self.assertRaises(ValueError):
            registry.register("say", "Duplicate", {}, lambda: "")

    def test_unlisted_tool_never_runs(self):
        hit = []
        registry = ToolRegistry()
        registry.register("danger", "Canary", {}, lambda: hit.append(1))
        result = Agent(lambda *args: Call("danger", {}), registry, Policy(max_steps=1)).run("hello")
        self.assertEqual(result.status, "step_limit")
        self.assertEqual(result.steps[0].status, "denied")
        self.assertEqual(hit, [])

    def test_path_traversal_and_mock_command_are_denied(self):
        with tempfile.TemporaryDirectory() as location:
            directory = Path(location)
            (directory / "approved.txt").write_text("data", encoding="utf-8")
            policy = Policy(allowed_paths={"approved.txt"}, allowed_commands={"status"},
                            allowed_tools={"file_read", "bash_mock"})
            registry = build_tools(policy, directory)
            deadline = Deadline(10, lambda: 0)
            self.assertEqual(registry.execute("file_read", {"path": "approved.txt"}, policy, deadline), "data")
            for name, arguments in (("file_read", {"path": "../approved.txt"}),
                                    ("bash_mock", {"command": "deploy"}),
                                    ("bash_mock", {"command": "status; whoami"})):
                with self.subTest(name=name, arguments=arguments), self.assertRaises(PolicyError):
                    registry.execute(name, arguments, policy, deadline)
            self.assertEqual(registry.execute("bash_mock", {"command": "status"}, policy, deadline),
                             "Mock worker is ready.")

    def test_fixture_caps_and_symlink(self):
        with tempfile.TemporaryDirectory() as location:
            directory = Path(location)
            (directory / "large.txt").write_bytes(b"12345")
            with self.assertRaises(PolicyError):
                Policy(allowed_paths={"large.txt"}, max_bytes=4).read_fixtures(directory)
            link = directory / "link.txt"
            try:
                link.symlink_to(directory / "large.txt")
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            with self.assertRaises(PolicyError):
                Policy(allowed_paths={"link.txt"}).read_fixtures(directory)

    def test_deadline_rejects_late_model_action(self):
        now = [0.0]
        registry = ToolRegistry()
        hit = []
        registry.register("say", "Canary", {}, lambda: hit.append(1))

        def slow_model(*args):
            now[0] += 2
            return Call("say", {})

        agent = Agent(slow_model, registry, Policy(allowed_tools={"say"}, timeout_s=1),
                      clock=lambda: now[0])
        result = agent.run("hello")
        self.assertEqual(result.status, "timeout")
        self.assertEqual(result.steps[0].status, "timeout")
        self.assertFalse(hit)

    def test_deadline_discards_late_tool_output(self):
        now = [0.]
        registry = ToolRegistry()

        def slow_tool():
            now[0] += 2
            return "too late"

        registry.register("say", "Slow tool", {}, slow_tool)
        agent = Agent(lambda *args: Call("say", {}), registry,
                      Policy(allowed_tools={"say"}, timeout_s=1), clock=lambda: now[0])
        result = agent.run("hello")
        self.assertEqual(result.status, "timeout")
        self.assertNotIn("too late", result.steps[0].observation)

    def test_trace_appends_across_runs_without_observation(self):
        with tempfile.TemporaryDirectory() as location:
            path = Path(location) / "trace.jsonl"
            registry = ToolRegistry()
            registry.register("say", "Return text", {"text": Field("string")}, lambda text: text)

            def model(prompt, steps, tools):
                return Call("say", {"text": "fixture content"}, "public label") if not steps else Finish("ok")

            agent = Agent(model, registry, Policy(allowed_tools={"say"}), Trace(path))
            for _ in range(2):
                self.assertEqual(agent.run("secret prompt").answer, "ok")
            raw = path.read_text(encoding="utf-8")
            data = [json.loads(line) for line in raw.splitlines()]
            self.assertEqual([entry["index"] for entry in data], [1, 2, 1, 2])
            self.assertEqual(len({entry["run_id"] for entry in data}), 2)
            for private_text in ("fixture content", "secret prompt", "public label"):
                self.assertNotIn(private_text, raw)
            self.assertNotIn("observation", data[0])

    def test_utf8_limit_and_nan(self):
        registry = ToolRegistry()
        registry.register("read", "Read text", {"name": Field("string")}, lambda name: "é" * 32)
        registry.register("number", "Echo number", {"n": Field("number")}, str)
        policy = Policy(max_bytes=48, allowed_tools={"read", "number"})
        deadline = Deadline(1, lambda: 0)
        with self.assertRaises(PolicyError):
            registry.execute("read", {"name": "alpha"}, policy, deadline)
        with self.assertRaises(PolicyError):
            registry.execute("number", {"n": float("nan")}, policy, deadline)


if __name__ == "__main__":
    unittest.main()
