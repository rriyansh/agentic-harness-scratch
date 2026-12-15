"""A model requests an action or returns an answer; observations feed the next step."""
from dataclasses import dataclass
import time
from typing import Callable

from .sandbox import Deadline, Policy, PolicyError
from .tools import ToolRegistry


@dataclass(frozen=True)
class Call:
    tool: str
    arguments: dict
    label: str = ""  # A short intent safe to display, not hidden reasoning.


@dataclass(frozen=True)
class Finish:
    answer: str


@dataclass(frozen=True)
class Step:
    index: int
    label: str
    tool: str | None
    status: str
    observation: str
    elapsed_ms: int


@dataclass(frozen=True)
class Result:
    status: str
    answer: str | None
    steps: tuple[Step, ...]
    run_id: str | None = None


def run_loop(prompt: str, model: Callable,
             tools: ToolRegistry, policy: Policy, observer: Callable[[Step], None],
             clock: Callable[[], float] = time.monotonic) -> Result:
    policy.check_text(prompt)
    started = clock()
    deadline = Deadline(started + policy.timeout_s, clock)
    steps: list[Step] = []
    for index in range(1, policy.max_steps + 1):
        tool = None
        label = "Decide next action"
        result_answer = None
        try:
            deadline.check()
            catalog = tools.list(policy)
            known_tools = frozenset(entry["name"] for entry in catalog)
            decision = model(prompt, tuple(steps), catalog)
            deadline.check()
            if type(decision) is Finish:
                policy.check_text(decision.answer)
                result_answer = decision.answer
                status, observation = "finished", "Final answer returned"
            elif type(decision) is Call:
                policy.check_text(decision.tool)
                policy.check_text(decision.label)
                tool = decision.tool if decision.tool in known_tools else "(denied tool)"
                label = decision.label or "Use registered tool"
                observation = tools.execute(decision.tool, decision.arguments, policy, deadline)
                status = "allowed"
            else:
                status, observation = "failed", "Model must return Call or Finish"
        except TimeoutError:
            status, observation = "timeout", "Run deadline exceeded"
        except PolicyError as exc:
            status, observation = "denied", str(exc)
        except Exception as exc:
            status, observation = "failed", f"Trusted callback raised {type(exc).__name__}"
        # Keep operational error messages and trusted tool output bounded even
        # when a caller configures an unusually small max_bytes.
        observation = observation.encode("utf-8", errors="replace")[:policy.max_bytes].decode(
            "utf-8", errors="ignore"
        )
        step = Step(index, label, tool, status, observation, int((clock() - started) * 1000))
        steps.append(step)
        observer(step)
        if status in {"finished", "failed", "timeout"}:
            return Result(status, result_answer, tuple(steps))
    return Result("step_limit", None, tuple(steps))
