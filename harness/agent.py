"""Compose a trusted model adapter, permission policy, and optional observer."""
from collections.abc import Callable
from dataclasses import replace
import time

from .loop import Result, Step, run_loop
from .sandbox import Policy
from .tools import ToolRegistry
from .trace import Trace


class Agent:
    def __init__(self, model: Callable, tools: ToolRegistry, policy: Policy,
                 trace: Trace | None = None, *, clock: Callable[[], float] = time.monotonic):
        if not callable(model) or not callable(clock):
            raise TypeError("model and clock must be callable")
        self.model, self.tools, self.policy = model, tools, policy
        self.trace, self.clock = trace, clock

    def run(self, prompt: str, *, on_step: Callable[[Step], None] | None = None) -> Result:
        run_id = self.trace.new_run() if self.trace else None

        def observe(step: Step) -> None:
            if self.trace:
                self.trace.append(run_id, step)
            if on_step:
                on_step(step)

        result = run_loop(prompt, self.model, self.tools, self.policy, observe, self.clock)
        return replace(result, run_id=run_id) if run_id is not None else result
