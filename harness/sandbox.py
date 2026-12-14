"""In-process permission checks for trusted Python code, not OS isolation."""
from dataclasses import dataclass, field
from pathlib import Path
import math
import re
import time
from typing import Callable


class PolicyError(ValueError):
    """A request exceeded a capability or resource limit."""


_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", re.ASCII)


@dataclass(frozen=True)
class Policy:
    allowed_paths: frozenset[str] = field(default_factory=frozenset)
    allowed_commands: frozenset[str] = field(default_factory=frozenset)
    allowed_tools: frozenset[str] = field(default_factory=frozenset)
    timeout_s: float = 2.0
    max_steps: int = 8
    max_bytes: int = 4096

    def __post_init__(self):
        for attribute in ("allowed_paths", "allowed_commands", "allowed_tools"):
            original = getattr(self, attribute)
            if isinstance(original, (str, bytes)):
                raise ValueError(f"{attribute} must be a collection of names")
            names = frozenset(original)
            if any(not isinstance(name, str) or not _NAME.fullmatch(name)
                   for name in names):
                raise ValueError(f"invalid name in {attribute}")
            object.__setattr__(self, attribute, names)
        if (type(self.timeout_s) not in (float, int)
                or not 0 < self.timeout_s <= 60
                or not math.isfinite(self.timeout_s)):
            raise ValueError("timeout_s must be in (0, 60]")
        if type(self.max_steps) is not int or not 1 <= self.max_steps <= 100:
            raise ValueError("max_steps must be in [1, 100]")
        if type(self.max_bytes) is not int or not 1 <= self.max_bytes <= 65536:
            raise ValueError("max_bytes must be in [1, 65536]")

    def check_text(self, text: str) -> None:
        if type(text) is not str or len(text) > self.max_bytes:
            raise PolicyError("invalid text or byte limit exceeded")
        try:
            size = len(text.encode("utf-8"))
        except UnicodeError as exc:
            raise PolicyError("text must be valid UTF-8") from exc
        if size > self.max_bytes:
            raise PolicyError("byte limit exceeded")

    def check_command(self, name: str) -> None:
        if type(name) is not str or name not in self.allowed_commands:
            raise PolicyError("mock command denied")

    def read_fixtures(self, root: Path) -> dict[str, str]:
        """Load named fixtures under a host-controlled, trusted directory."""
        root = root.resolve(strict=True)
        if not root.is_dir():
            raise PolicyError("fixture root is not a directory")
        remaining = self.max_bytes
        fixtures = {}
        for name in sorted(self.allowed_paths):
            path = root / name
            if path.is_symlink() or path.resolve(strict=True).parent != root or not path.is_file():
                raise PolicyError("fixture must be a regular file directly in the approved directory")
            with path.open("rb") as handle:
                data = handle.read(remaining + 1)
            if len(data) > remaining:
                raise PolicyError("combined fixtures exceed byte limit")
            try:
                fixtures[name] = data.decode("utf-8")
            except UnicodeError as exc:
                raise PolicyError("fixture is not valid UTF-8") from exc
            remaining -= len(data)
        return fixtures


@dataclass(frozen=True)
class Deadline:
    expires: float
    clock: Callable[[], float] = time.monotonic

    def check(self) -> None:
        if self.clock() >= self.expires:
            raise TimeoutError("run deadline exceeded")
