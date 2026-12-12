"""Transparent advanced metrics; never infer code quality or employee performance."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
from statistics import median

from .analytics import author_datetime, churn
from .github import GitHubError
from .repository import Repository, Commit


def hotspots(repo: Repository, commits: list[Commit], paths=()) -> list[dict]:
    rows = churn(repo, commits, paths=paths)
    for row in rows:
        row["churn"] = row["added"] + row["deleted"]
    return sorted(rows, key=lambda r: (-r["commits"], -r["churn"], r["path"]))


def health(commits: list[Commit]) -> dict:
    counts = sorted(Counter(c.email.casefold() for c in commits).values(), reverse=True)
    total = len(commits)
    return {"commits": total, "contributors": len(counts),
            "top_contributor_share": round(counts[0] / total, 4) if total else None,
            "top_three_share": round(sum(counts[:3]) / total, 4) if total else None,
            "contributors_for_half": next((i for i in range(1, len(counts)+1)
                                           if sum(counts[:i]) * 2 >= total), None),
            "active_days": len({author_datetime(c.date).date() for c in commits})}


def divergence(repo: Repository, base: str, target: str) -> tuple[int, int]:
    left, right = repo.resolve(base), repo.resolve(target)
    raw = repo.run("rev-list", "--left-right", "--count", left + "..." + right, "--")
    behind, ahead = (int(x) for x in raw.split())
    return behind, ahead


def branches(repo: Repository, base: str | None, *, stale_days: int = 90,
             today: date | None = None) -> list[dict]:
    today = today or datetime.now(timezone.utc).date()
    rows = []
    for ref in repo.refs():
        if not ref.name.startswith(("refs/heads/", "refs/remotes/")) or ref.symbolic_target:
            continue
        last = author_datetime(repo.run("show", "-s", "--format=%cI", ref.sha, "--").decode().strip())
        age = (today - last.date()).days
        behind, ahead = divergence(repo, base, ref.sha) if base and not repo.shallow else (None,None)
        rows.append({"ref": ref.name, "sha": ref.sha, "last_commit": last.isoformat(),
                     "days_since_commit": age, "stale": age >= stale_days,
                     "behind": behind, "ahead": ahead,
                     "merged_into_base": ahead == 0 if ahead is not None else None})
    return rows


def releases(repo: Repository) -> list[dict]:
    """Tag inventory, not GitHub Release objects."""
    rows = []
    for ref in repo.refs():
        if not ref.name.startswith("refs/tags/"):
            continue
        try:
            sha = repo.resolve(ref.name)
        except Exception as exc:
            from .repository import GitError
            if not isinstance(exc, GitError):
                raise
            continue
        raw = repo.run("for-each-ref", "--format=%(creatordate:iso-strict)", ref.name).decode().splitlines()
        if len(raw) != 1 or not raw[0]:
            continue
        stamp = author_datetime(raw[0])
        rows.append({"tag": ref.name[len("refs/tags/"):], "sha": sha,
                     "annotated": ref.object_type == "tag", "date": stamp.isoformat()})
    rows.sort(key=lambda r: (r["date"], r["tag"]))
    previous = None
    for row in rows:
        stamp = author_datetime(row["date"])
        row["days_since_previous_tag"] = (stamp - previous).total_seconds() / 86400 if previous else None
        previous = stamp
    return rows


def compare(repo: Repository, base: str, target: str) -> dict:
    if repo.shallow:
        raise ValueError("Revision comparison requires complete history.")
    behind, ahead = divergence(repo, base, target)
    return {"base": repo.resolve(base), "target": repo.resolve(target),
            "base_only_commits": behind, "target_only_commits": ahead,
            "target_contains_base": behind == 0}


def _hours(start, end):
    if not start or not end:
        return None
    seconds = (author_datetime(end) - author_datetime(start)).total_seconds()
    return seconds / 3600 if seconds >= 0 else None


def _median(values):
    valid = [v for v in values if v is not None]
    return round(median(valid), 2) if valid else None


def _in_window(stamp, since, until):
    d = author_datetime(stamp).date()
    return (since is None or d >= since) and (until is None or d <= until)


def _unique(rows):
    result = {}
    for row in rows:
        if row.id in result:
            raise GitHubError("GitHub result changed during pagination.")
        result[row.id] = row
    return list(result.values())


def engineering(client, owner, name, *, since=None, until=None):
    """Created-date cohorts; unavailable API sections are never fabricated as zeros."""
    result = {}
    for key, method in (("pull_requests", client.pull_requests), ("issues", client.issues),
                        ("workflows", client.workflow_runs)):
        try:
            rows = [r for r in _unique(method(owner, name)) if _in_window(r.created_at, since, until)]
            if key == "pull_requests":
                metrics = {"total": len(rows), "open": sum(r.state == "open" for r in rows),
                           "merged": sum(r.merged_at is not None for r in rows),
                           "median_merge_hours": _median(_hours(r.created_at,r.merged_at) for r in rows)}
            elif key == "issues":
                metrics = {"total": len(rows), "open": sum(r.state == "open" for r in rows),
                           "closed": sum(r.state == "closed" for r in rows),
                           "median_close_hours": _median(_hours(r.created_at,r.closed_at) for r in rows
                                                         if r.state == "closed")}
            else:
                finished = [r for r in rows if r.status == "completed"]
                decisive = [r for r in finished if r.conclusion in ("success","failure")]
                successes = sum(r.conclusion == "success" for r in decisive)
                metrics = {"total": len(rows), "completed": len(finished),
                           "successes": successes, "failures": len(decisive)-successes,
                           "success_rate": round(successes/len(decisive),4) if decisive else None,
                           "median_run_elapsed_hours": _median(_hours(r.run_started_at,r.updated_at) for r in finished)}
            result[key] = {"available": True, "metrics": metrics}
        except GitHubError as exc:
            if exc.status == 401:
                raise
            result[key] = {"available": False, "metrics": None,
                           "reason": "rate_limited" if exc.retry_after is not None else
                           "permission_or_unavailable" if exc.status in (403,404) else "api_error"}
    return result
