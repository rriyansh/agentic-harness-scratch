"""Register trusted functions with a small, strict, scalar argument schema."""
from dataclasses import dataclass
import json
import math
import re
from typing import Callable

from .sandbox import Deadline, Policy, PolicyError

_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}", re.ASCII)
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


@dataclass(frozen=True)
class Field:
    kind: str
    required: bool = True

    def __post_init__(self):
        if self.kind not in _TYPES or type(self.required) is not bool:
            raise ValueError("unsupported schema field type")

    def accepts(self, value: object) -> bool:
        expected = _TYPES[self.kind]
        valid = type(value) in expected if isinstance(expected, tuple) else type(value) is expected
        return valid and (type(value) is not float or math.isfinite(value))


@dataclass(frozen=True)
class _Tool:
    description: str
    fields: dict[str, Field]
    handler: Callable[..., str]


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, _Tool] = {}

    def register(self, name: str, description: str,
                 fields: dict[str, Field], handler: Callable[..., str]) -> None:
        if not _NAME.fullmatch(name) or name in self._tools:
            raise ValueError("invalid or duplicate tool name")
        if not isinstance(description, str) or not description.strip() or not callable(handler):
            raise ValueError("description and callable handler required")
        if len(fields) > 16 or any(not _NAME.fullmatch(key) or not isinstance(spec, Field)
                                   for key, spec in fields.items()):
            raise ValueError("invalid tool schema")
        self._tools[name] = _Tool(description, dict(fields), handler)

    def list(self, policy: Policy) -> tuple[dict, ...]:
        return tuple({"name": name, "description": tool.description,
                      "parameters": {"type": "object", "additionalProperties": False,
                                     "properties": {k: {"type": v.kind} for k, v in tool.fields.items()},
                                     "required": [k for k, v in tool.fields.items() if v.required]}}
                     for name, tool in sorted(self._tools.items()) if name in policy.allowed_tools)

    def execute(self, name: str, arguments: dict, policy: Policy, deadline: Deadline) -> str:
        deadline.check()
        if type(name) is not str or name not in policy.allowed_tools or name not in self._tools:
            raise PolicyError("tool denied")
        tool = self._tools[name]
        if type(arguments) is not dict or len(arguments) > len(tool.fields):
            raise PolicyError("invalid arguments")
        if any(type(k) is not str or k not in tool.fields for k in arguments):
            raise PolicyError("unexpected argument")
        for key, field in tool.fields.items():
            if key not in arguments:
                if field.required:
                    raise PolicyError(f"missing argument: {key}")
            elif not field.accepts(arguments[key]):
                raise PolicyError(f"invalid argument type: {key}")
            elif type(arguments[key]) is str:
                policy.check_text(arguments[key])
            elif type(arguments[key]) is int and arguments[key].bit_length() > policy.max_bytes * 3:
                raise PolicyError("integer exceeds argument size limit")
        try:
            policy.check_text(json.dumps(arguments, ensure_ascii=False, allow_nan=False))
        except (TypeError, ValueError) as exc:
            raise PolicyError("arguments exceed serialization limits") from exc
        output = tool.handler(**arguments)
        deadline.check()
        policy.check_text(output)
        return output
