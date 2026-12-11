"""Command-line entry point."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from . import __version__, analytics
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
    p = argparse.ArgumentParser(description="Analyze local Git history (HEAD).")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("command", nargs="?", default="overview",
                   choices=["overview", "contributors", "activity", "churn"])
    p.add_argument("--repo", default=".", help="Repository directory (default: current)")
    p.add_argument("--since", type=iso_date, help="Inclusive UTC author date")
    p.add_argument("--until", type=iso_date, help="Inclusive UTC author date")
    p.add_argument("--group", choices=["day", "week", "month"], default="month")
    p.add_argument("--limit", type=positive, help="Maximum rows (default: all)")
    p.add_argument("--json", action="store_true", help="Machine-readable output")
    return p


def safe(value: object) -> str:
    if value is None:
        return "-"
    return str(value).encode("unicode_escape").decode("ascii")


def main(argv: list[str] | None = None) -> int:
    p = parser()
    args = p.parse_args(argv)
    if args.since and args.until and args.since > args.until:
        p.error("--since must not be after --until")
    try:
        repo = Repository(args.repo)
        commits = analytics.select(repo.commits(), args.since, args.until)
        if args.command == "overview":
            result = analytics.overview(commits)
        elif args.command == "contributors":
            result = analytics.contributors(commits)
        elif args.command == "activity":
            result = analytics.activity(commits, args.group)
        else:
            result = analytics.churn(repo, commits)
        if isinstance(result, list) and args.limit:
            result = result[:args.limit]
        if args.json:
            print(json.dumps({"schema_version": 1, "command": args.command,
                              "shallow": repo.shallow, "head": repo.head,
                              "result": result}, ensure_ascii=True, indent=2))
        else:
            if repo.shallow:
                print("Warning: shallow clone; history is incomplete.", file=sys.stderr)
            if isinstance(result, dict):
                for key, value in result.items():
                    print(f"{key.replace('_', ' ').title()}: {safe(value)}")
            elif not result:
                print("No matching history.")
            else:
                columns = list(result[0])
                print("  ".join(columns))
                for row in result:
                    print("  ".join(safe(row[key]) for key in columns))
        return 0
    except (GitError, OSError, ValueError) as exc:
        print(f"git-insights: {safe(exc)}", file=sys.stderr)
        return 1
