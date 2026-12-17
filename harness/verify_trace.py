"""Verify that a demo JSON summary matches its records in a local JSONL trace."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
from typing import BinaryIO

from .trace import MAX_RECORD_BYTES, release_report_digest
_TERMINAL = {"finished", "failed", "timeout"}
_EVENTS = {"allowed", "denied"} | _TERMINAL


def _reject_non_json(value: str) -> None:
    raise ValueError("Non-JSON numeric constant")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError("duplicate JSON key")
        fields[key] = value
    return fields


def _read_object(record: bytes, name: str) -> dict:
    if len(record) > MAX_RECORD_BYTES:
        raise ValueError(f"{name} exceeds 64 KiB")
    try:
        value = json.loads(
            record.decode("utf-8"), parse_constant=_reject_non_json, object_pairs_hook=_unique_object,
        )
    except (UnicodeError, ValueError, RecursionError):
        raise ValueError(f"{name} is not valid UTF-8 JSON") from None
    if not isinstance(value, dict):
        raise ValueError(f"{name} is not a JSON object")
    return value


def _read_summary(handle: BinaryIO) -> dict:
    summary = _read_object(handle.read(MAX_RECORD_BYTES + 1), "summary")
    run_id = summary.get("run_id")
    steps = summary.get("steps")
    outcomes = summary.get("outcomes")
    version = summary.get("schema_version")
    status = summary.get("status")
    if (
        type(version) is not int or version != 1
        or not isinstance(run_id, str) or re.fullmatch(r"[0-9a-f]{32}", run_id) is None
        or type(steps) is not int or steps <= 0
        or not isinstance(status, str) or status not in (_TERMINAL | {"step_limit"})
        or not isinstance(outcomes, dict)
        or any(key not in _EVENTS or type(count) is not int or count <= 0
               for key, count in outcomes.items())
        or sum(outcomes.values()) != steps
    ):
        raise ValueError("summary does not match the demo's version 1 schema")
    records = summary.get("step_records")
    if "step_records" in summary and (
        not isinstance(records, list) or len(records) != steps
        or any(not isinstance(item, dict) or set(item) != {"tool", "status"}
               or (item["tool"] is not None and not isinstance(item["tool"], str))
               or not isinstance(item["status"], str) or item["status"] not in _EVENTS
               for item in records)
    ):
        raise ValueError("summary contains invalid step records")
    if "release_report" in summary and records is None:
        raise ValueError("release summary requires ordered step records")
    return summary


def check_trace(summary: dict, handle: BinaryIO) -> str | None:
    counts: Counter[str] = Counter()
    expected_records = summary.get("step_records")
    count = 0
    fallback_status = "step_limit"
    mismatch = None
    line_number = 0
    while record := handle.readline(MAX_RECORD_BYTES + 1):
        line_number += 1
        name = f"trace line {line_number}"
        event = _read_object(record, name)
        if not record.endswith(b"\n"):
            raise ValueError(f"{name} in the demo trace is unterminated")
        if event.get("run_id") != summary["run_id"]:
            continue
        count += 1
        index, status = event.get("index"), event.get("status")
        if type(index) is not int or index != count or fallback_status != "step_limit":
            mismatch = "trace steps are out of order or appear after a terminal step"
        if not isinstance(status, str) or status not in _EVENTS:
            raise ValueError(f"{name} has an invalid event status")
        if expected_records is not None and count <= len(expected_records):
            if "tool" not in event or expected_records[count - 1] != {"tool": event["tool"], "status": status}:
                mismatch = "trace tool or status differs from the ordered step records"
        if "release_report_sha256" in event:
            expected_digest = event["release_report_sha256"]
            report = summary.get("release_report")
            if not isinstance(expected_digest, str) or re.fullmatch(r"[0-9a-f]{64}", expected_digest) is None:
                raise ValueError(f"{name} has an invalid release-report digest")
            if event.get("tool") != "release_packet_check" or status != "allowed":
                mismatch = mismatch or "trace digest is not attached to a successful release check"
            try:
                if not isinstance(report, dict) or release_report_digest(report) != expected_digest:
                    mismatch = "release report differs from the trace digest"
            except (ValueError, RecursionError):
                raise ValueError("summary contains an invalid release report") from None
        counts[status] += 1
        if status in _TERMINAL:
            fallback_status = status

    if mismatch:
        return mismatch
    if not count:
        return "trace does not contain the summary run ID"
    if count != summary["steps"] or dict(counts) != summary["outcomes"]:
        return "trace steps or outcome counts differ from the summary"
    if fallback_status != summary["status"]:
        return "trace terminal status differs from the summary"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    try:
        with args.summary.open("rb") as handle:
            summary = _read_summary(handle)
        with args.trace.open("rb") as handle:
            mismatch = check_trace(summary, handle)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"verify-trace: {exc}\n")
    if mismatch:
        parser.exit(1, f"verify-trace: {mismatch}\n")
    print(f"Verified {summary['steps']} trace steps for run {summary['run_id']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
