"""Deterministic reports over the commits reachable from HEAD."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone

from .repository import Commit, Repository


def select(commits: list[Commit], since: date | None, until: date | None) -> list[Commit]:
    def day(commit: Commit) -> date:
        return datetime.fromisoformat(commit.date).astimezone(timezone.utc).date()

    return [c for c in commits if (since is None or day(c) >= since)
            and (until is None or day(c) <= until)]


def overview(commits: list[Commit]) -> dict:
    dates = sorted(datetime.fromisoformat(c.date).astimezone(timezone.utc)
                   for c in commits)
    return {"commits": len(commits),
            "contributors": len({c.email.casefold() for c in commits}),
            "first_commit": dates[0].isoformat() if dates else None,
            "last_commit": dates[-1].isoformat() if dates else None}


def contributors(commits: list[Commit]) -> list[dict]:
    counts = Counter(c.email.casefold() for c in commits)
    names = {}
    for c in commits:
        names.setdefault(c.email.casefold(), c.name)
    return [{"name": names[email], "email": email, "commits": count}
            for email, count in sorted(counts.items(), key=lambda p: (-p[1], p[0]))]


def activity(commits: list[Commit], group: str) -> list[dict]:
    counts = Counter()
    for c in commits:
        dt = datetime.fromisoformat(c.date).astimezone(timezone.utc)
        if group == "month":
            bucket = dt.strftime("%Y-%m")
        elif group == "week":
            year, week, _ = dt.isocalendar()
            bucket = f"{year:04d}-W{week:02d}"
        else:
            bucket = dt.date().isoformat()
        counts[bucket] += 1
    return [{"period": period, "commits": count}
            for period, count in sorted(counts.items())]


def churn(repo: Repository, commits: list[Commit]) -> list[dict]:
    files: dict[str, dict] = {}
    for commit in commits:
        for change in repo.changes(commit.sha):
            row = files.setdefault(change.path, {"path": change.path, "commits": 0,
                                    "added": 0, "deleted": 0, "binary_changes": 0})
            row["commits"] += 1
            if change.added is None or change.deleted is None:
                row["binary_changes"] += 1
            else:
                row["added"] += change.added
                row["deleted"] += change.deleted
    return sorted(files.values(),
                  key=lambda r: (-(r["added"] + r["deleted"]), -r["commits"], r["path"]))
