"""Deterministic reports over the commits reachable from HEAD."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone

from .repository import Commit, Repository


def author_datetime(value: str) -> datetime:
    """Parse Git ISO timestamps consistently on Python 3.10 and newer."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Git author date must include a timezone.")
    return parsed.astimezone(timezone.utc)


def select(commits: list[Commit], since: date | None, until: date | None) -> list[Commit]:
    def day(commit: Commit) -> date:
        return author_datetime(commit.date).date()

    return [c for c in commits if (since is None or day(c) >= since)
            and (until is None or day(c) <= until)]


def overview(commits: list[Commit]) -> dict:
    dates = sorted(author_datetime(c.date)
                   for c in commits)
    active_days = len({d.date() for d in dates})
    return {"active_days": active_days,
            "history_span_days": (dates[-1].date() - dates[0].date()).days if dates else None,
            "commits": len(commits),
            "contributors": len({c.email.casefold() for c in commits}),
            "first_commit": dates[0].isoformat() if dates else None,
            "last_commit": dates[-1].isoformat() if dates else None}


def contributors(commits: list[Commit]) -> list[dict]:
    counts = Counter(c.email.casefold() for c in commits)
    names = {}
    for c in sorted(commits, key=lambda c: (author_datetime(c.date), c.sha), reverse=True):
        names.setdefault(c.email.casefold(), c.name)
    return [{"name": names[email], "email": email, "commits": count}
            for email, count in sorted(counts.items(), key=lambda p: (-p[1], p[0]))]


def activity(commits: list[Commit], group: str) -> list[dict]:
    counts = Counter()
    for c in commits:
        dt = author_datetime(c.date)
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


def churn(repo: Repository, commits: list[Commit], *, paths: tuple[str, ...] = ()) -> list[dict]:
    files: dict[str, dict] = {}
    for _, changes in repo.iter_changes(c.sha for c in commits):
        for change in changes:
            if paths and not any(p == "." or change.path == p or change.path.startswith(p + "/")
                                 for p in paths):
                continue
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
