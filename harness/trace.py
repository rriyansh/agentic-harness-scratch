"""Append one JSON object per step; observations and prompts stay out by default."""
from dataclasses import asdict
import json
from pathlib import Path
from uuid import uuid4

from .loop import Step


class Trace:
    def __init__(self, path: Path, *, include_observation: bool = False):
        self.path = Path(path)
        self.include_observation = include_observation

    def new_run(self) -> str:
        return uuid4().hex

    def append(self, run_id: str, step: Step) -> None:
        record = {"run_id": run_id, **asdict(step)}
        if not self.include_observation:
            del record["observation"]
        # Public labels are displayed to the caller but may include model text.
        # Persist only operational fields, not free-form hints.
        del record["label"]
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=True, allow_nan=False) + "\n")
