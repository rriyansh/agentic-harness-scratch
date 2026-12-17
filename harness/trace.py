"""Append one JSON object per step; observations and prompts stay out by default."""
from collections.abc import Iterable
from dataclasses import asdict
import io
import json
from pathlib import Path
import re
import stat
from uuid import uuid4

from .loop import Step

MAX_RECORD_BYTES = 64 * 1024


def validate_trace_path(path: Path, inputs: Iterable[Path]) -> None:
    resolved = path.resolve()
    protected = tuple(inputs)
    if resolved in protected:
        raise ValueError("--trace must not name an evidence input")
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISREG(mode):
        raise ValueError("--trace must be a regular file; symlinks are not accepted")
    for source in protected:
        try:
            if path.samefile(source):
                raise ValueError("--trace must not alias an evidence input")
        except FileNotFoundError:
            continue


def _looks_like_trace_record(record: bytes) -> bool:
    try:
        value = json.loads(record.decode("utf-8"))
    except (ValueError, RecursionError):
        return False
    if not isinstance(value, dict):
        return False
    run_id = value.get("run_id")
    index = value.get("index")
    status = value.get("status")
    return (
        isinstance(run_id, str) and re.fullmatch(r"[0-9a-f]{32}", run_id) is not None
        and type(index) is int and index > 0
        and isinstance(status, str)
        and status in ("allowed", "denied", "finished", "failed", "timeout")
        and "tool" in value and (value["tool"] is None or isinstance(value["tool"], str))
    )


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
            end = handle.seek(0, io.SEEK_END)
            if end:
                offset = max(0, end - MAX_RECORD_BYTES - 1)
                handle.seek(offset)
                tail = handle.read(MAX_RECORD_BYTES + 1)
                if not tail.endswith(b"\n"):
                    raise OSError("existing trace does not end with a newline; choose a new trace path")
                _, boundary, record = tail[:-1].rpartition(b"\n")
                # Read at most one bounded record and its preceding delimiter.
                if (offset and not boundary) or len(record) + 1 > MAX_RECORD_BYTES:
                    raise OSError("existing trace has an oversized last record; choose a new trace path")
                if not _looks_like_trace_record(record):
                    raise OSError("existing file does not end with a trace record; choose a new trace path")
            handle.write(line)
