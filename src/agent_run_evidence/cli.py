"""Command-line interface for `agent-run-evidence`."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from . import __version__
from .models import ValidationReport
from .validator import SUPPORTED_SCHEMA_VERSION, validate_file


def _format_text(report: ValidationReport) -> str:
    status = "VALID" if report.valid else "INVALID"
    lines = [
        f"Status: {status}" + (" (strict)" if report.strict else ""),
        f"Schema: {report.schema_version or 'unknown'}",
    ]
    if report.bundle_id:
        lines.append(f"Bundle: {report.bundle_id}")
    s = report.summary
    lines.append(
        f"Records: {s.total_records} total, {s.unique_runs} unique, "
        f"{s.duplicate_identical_records} identical duplicates, "
        f"{s.duplicate_conflicting_records} conflicting duplicates"
    )
    if s.state_counts:
        states = ", ".join(f"{k}={v}" for k, v in s.state_counts.items())
        lines.append(f"States: {states}")
    lines.append(f"Findings: {s.error_count} error(s), {s.warning_count} warning(s)")
    if report.issues:
        lines.append("")
        for issue in report.issues:
            lines.append(f"[{issue.severity.value.upper()}] {issue.code} at {issue.path}: {issue.message}")
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-run-evidence",
        description="Offline-first validator for AI agent task status and completion evidence.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__} (schema {SUPPORTED_SCHEMA_VERSION})",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate_parser = subparsers.add_parser(
        "validate",
        help="Validate a run-evidence JSON bundle file.",
    )
    validate_parser.add_argument(
        "path",
        help="Path to the run-evidence JSON file.",
    )
    validate_parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    validate_parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as validation failures.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "validate":
        try:
            report = validate_file(args.path, strict=args.strict)
        except OSError as exc:
            msg = f"Failed to read input file '{args.path}': {exc.strerror or exc}"
            if args.format == "json":
                print(json.dumps({"error": "IO_ERROR", "message": msg}, indent=2))
            else:
                print(msg, file=sys.stderr)
            return 2
        except UnicodeDecodeError as exc:
            msg = f"Input file '{args.path}' is not valid UTF-8: {exc.reason}"
            if args.format == "json":
                print(json.dumps({"error": "INVALID_ENCODING", "message": msg}, indent=2))
            else:
                print(msg, file=sys.stderr)
            return 2
        except json.JSONDecodeError as exc:
            msg = f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
            if args.format == "json":
                print(json.dumps({"error": "JSON_DECODE_ERROR", "message": msg}, indent=2))
            else:
                print(msg, file=sys.stderr)
            return 2
        except RecursionError:
            msg = f"Input file '{args.path}' exceeds maximum supported JSON nesting depth."
            if args.format == "json":
                print(json.dumps({"error": "MAX_DEPTH_EXCEEDED", "message": msg}, indent=2))
            else:
                print(msg, file=sys.stderr)
            return 2
        except MemoryError:
            msg = f"Input file '{args.path}' exceeded available memory while validating."
            if args.format == "json":
                print(json.dumps({"error": "RESOURCE_LIMIT_EXCEEDED", "message": msg}, indent=2))
            else:
                print(msg, file=sys.stderr)
            return 2
        except ValueError as exc:
            msg = str(exc)
            if args.format == "json":
                print(json.dumps({"error": "INVALID_INPUT", "message": msg}, indent=2))
            else:
                print(msg, file=sys.stderr)
            return 2

        if args.format == "json":
            print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(_format_text(report))
        return 0 if report.valid else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
