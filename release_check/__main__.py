"""Release Readiness Agent CLI."""
import argparse
import json
from pathlib import Path
import sys

from harness.trace import resolve_cli_path, validate_trace_path

from .evidence import LIMITS
from .runner import evaluate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a local evidence packet. Never publishes.")
    parser.add_argument("--packet", required=True, type=Path, help="Directory containing release evidence")
    parser.add_argument("--json", action="store_true", help="Print the structured report on stdout")
    parser.add_argument("--trace", type=Path, help="Append local JSONL events to this file")
    args = parser.parse_args(argv)
    try:
        root = resolve_cli_path(args.packet)
        if not root.is_dir():
            parser.error("--packet must be an existing directory")
        if args.trace is not None:
            try:
                validate_trace_path(args.trace, (root / name for name in LIMITS))
            except ValueError as exc:
                parser.error(str(exc))
        report = evaluate(root, args.trace)
    except OSError as exc:
        detail = exc.strerror or str(exc)
        print(f"release-check: could not read the packet location or write the trace: {detail}",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        print(f"{report['decision']} | Release Readiness Agent")
        for finding in report["findings"]:
            links = ", ".join(source["path"] for source in finding["sources"])
            print(f"[{finding['status'].upper()}] {finding['gate']}: {finding['detail']} ({links})")
            if counts := finding["counts"]:
                print("  JUnit: {tests} total, {passed} passed, {failures} failed, "
                      "{errors} errors, {skipped} skipped.".format(**counts))
            if finding["remediation"]:
                print(f"  Next: {finding['remediation']}")
    return 0 if report["decision"] == "GO" else 1


if __name__ == "__main__":
    raise SystemExit(main())
