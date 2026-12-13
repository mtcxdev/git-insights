"""Command-line entry point."""
from __future__ import annotations

import argparse
import sys
from datetime import date

from . import __version__
from .exports import FORMATS, export_report
from .reports import COMMANDS, ReportOptions, build_report
from .repository import GitError, Repository


def iso_date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return parsed
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD") from exc


def positive(value: str) -> int:
    try:
        result = int(value)
        if result < 1:
            raise ValueError
        return result
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a positive integer") from exc


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Analyze local Git history. Defaults to overview of HEAD.", epilog="Optional support: https://github.com/sponsors/mtcxdev",
                                allow_abbrev=False)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("command", nargs="?", default="overview", choices=COMMANDS,
                   help="Report to generate; refs lists branches and tags")
    p.add_argument("--repo", default=".", help="Repository directory (default: current)")
    scope = p.add_mutually_exclusive_group()
    scope.add_argument("--revision", "--branch", dest="revision",
                       help="Commit, branch or tag to analyze (default: HEAD)")
    scope.add_argument("--all", dest="all_refs", action="store_true",
                       help="Analyze unique commits reachable from all local refs")
    p.add_argument("--since", type=iso_date, help="Inclusive UTC author date (YYYY-MM-DD)")
    p.add_argument("--until", type=iso_date, help="Inclusive UTC author date (YYYY-MM-DD)")
    p.add_argument("--author", help="Case-insensitive author name or email substring")
    p.add_argument("--path", dest="paths", action="append", default=[],
                   help="Literal root-relative file or directory (repeatable, use /)")
    p.add_argument("--group", choices=["day", "week", "month"], default=None,
                   help="Activity grouping (default: month)")
    p.add_argument("--base", help="Base revision for compare or branches")
    p.add_argument("--stale-days", type=positive, default=None, help="Branch inactivity threshold (default: 90)")
    p.add_argument("--limit", type=positive, help="Maximum report rows (default: all)")
    output = p.add_mutually_exclusive_group()
    output.add_argument("--format", dest="output_format", choices=["terminal", *FORMATS], default=None,
                        help="Output format")
    output.add_argument("--json", action="store_true",
                        help="Alias for --format json")
    return p


def safe(value: object) -> str:
    if value is None:
        return "-"
    return str(value).encode("unicode_escape").decode("ascii")


def print_terminal(report: dict) -> None:
    if report["shallow"]:
        print("Warning: shallow clone; history is incomplete.", file=sys.stderr)
    result = report["result"]
    if isinstance(result, dict):
        for key, value in result.items():
            print(f"{key.replace('_', ' ').title()}: {safe(value)}")
    elif not result:
        print("No matching refs." if report["command"] == "refs" else "No matching history.")
    else:
        columns = list(result[0])
        headers = [c.replace("_", " ").title() for c in columns]
        rows = [[safe(row[key]) for key in columns] for row in result]
        widths = [max(len(header), *(len(row[i]) for row in rows))
                  for i, header in enumerate(headers)]
        numeric = [all(isinstance(row[key], int) and not isinstance(row[key], bool)
                       for row in result) for key in columns]

        def line(values, header=False):
            return "  ".join(v.rjust(w) if num and not header else v.ljust(w)
                             for v, w, num in zip(values, widths, numeric)).rstrip()

        print(line(headers, header=True))
        print("  ".join("-" * w for w in widths))
        for row in rows:
            print(line(row))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "remote":
        from .remote import main as remote_main
        return remote_main(argv[1:])
    p = parser()
    args = p.parse_args(argv)
    try:
        if args.group is not None and args.command != "activity":
            raise ValueError("--group is only supported by activity.")
        if args.stale_days is not None and args.command != "branches":
            raise ValueError("--stale-days is only supported by branches.")
        options = ReportOptions(command=args.command, revision=args.revision,
                                all_refs=args.all_refs, since=args.since, until=args.until,
                                author=args.author, paths=tuple(args.paths),
                                group=args.group or "month", limit=args.limit,
                                base=args.base, stale_days=args.stale_days or 90)
    except ValueError as exc:
        p.error(str(exc))
    try:
        report = build_report(Repository(args.repo), options)
        if args.json or args.output_format in FORMATS:
            sys.stdout.write(export_report(report, "json" if args.json else args.output_format))
        else:
            print_terminal(report)
        return 0
    except BrokenPipeError:
        return 1
    except (GitError, OSError, ValueError) as exc:
        print(f"git-insights: {safe(exc)}", file=sys.stderr)
        return 1
