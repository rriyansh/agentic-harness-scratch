"""Append one JSON object per step; observations and prompts stay out by default."""
from collections.abc import Iterable
from dataclasses import asdict
import errno
import hashlib
import io
import json
from pathlib import Path
import re
import stat
from uuid import uuid4

from .loop import Step

MAX_RECORD_BYTES = 64 * 1024


def resolve_cli_path(path: Path) -> Path:
    try:
        try:
            return path.resolve(strict=True)
        except FileNotFoundError:
            # New trace paths are valid even though their leaf does not exist.
            return path.resolve()
    except RuntimeError as exc:
        # Python before 3.13 reports symlink cycles from resolve as RuntimeError.
        raise OSError(errno.ELOOP, "path contains a symbolic link loop") from exc
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise OSError(errno.ELOOP, "path contains a symbolic link loop") from exc
        raise


def validate_trace_path(path: Path, inputs: Iterable[Path]) -> None:
    resolved = resolve_cli_path(path)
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


def release_report_digest(report: dict) -> str:
    encoded = json.dumps(report, ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


class Trace:
    def __init__(self, path: Path, *, include_observation: bool = False,
                 include_release_report_digest: bool = False):
        self.path = Path(path)
        self.include_observation = include_observation
        self.include_release_report_digest = include_release_report_digest

    def new_run(self) -> str:
        return uuid4().hex

    def append(self, run_id: str, step: Step) -> None:
        record = {"run_id": run_id, **asdict(step)}
        if self.include_release_report_digest and step.tool == "release_packet_check" and step.status == "allowed":
            try:
                report = json.loads(step.observation)
                if not isinstance(report, dict):
                    raise ValueError("release report must be an object")
                record["release_report_sha256"] = release_report_digest(report)
            except (ValueError, RecursionError) as exc:
                raise OSError("release tool did not produce a digestible report") from exc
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
