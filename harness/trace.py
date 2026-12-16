"""Append one JSON object per step; observations and prompts stay out by default."""
from dataclasses import asdict
import io
import json
from pathlib import Path
from uuid import uuid4

from .loop import Step

MAX_RECORD_BYTES = 64 * 1024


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
        line = json.dumps(record, ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"
        if len(line) > MAX_RECORD_BYTES:
            raise OSError("trace record exceeds 64 KiB; disable observation recording or shorten the observation")
        with self.path.open("a+b") as handle:
            if handle.seek(0, io.SEEK_END):
                handle.seek(-1, io.SEEK_END)
                if handle.read(1) != b"\n":
                    raise OSError("existing trace does not end with a newline; choose a new trace path")
            handle.write(line)
