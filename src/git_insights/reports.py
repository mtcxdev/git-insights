"""Shared report orchestration for offline and future remote scans."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import PurePosixPath
from typing import Literal

from . import analytics, advanced, comprehensive
from .repository import Repository

COMMANDS = ("overview", "contributors", "activity", "churn", "refs", "hotspots", "health", "branches", "releases", "compare", "engineering", "comprehensive")
LOCAL_ONLY = frozenset(("refs", "branches", "releases", "compare"))


def normalize_path(value: str) -> str:
    """Accept literal repository-root-relative paths, including directory prefixes."""
    if not value or "\0" in value or value.startswith("/") or ".." in value.split("/"):
        raise ValueError("Paths must be literal, repository-root-relative paths without '..'.")
    if len(value) >= 2 and value[0].isalpha() and value[1] == ":":
        raise ValueError("Paths must be repository-root-relative, not drive paths.")
    return str(PurePosixPath(value))


@dataclass(frozen=True)
class ReportOptions:
    command: str = "overview"
    revision: str | None = None
    all_refs: bool = False
    since: date | None = None
    until: date | None = None
    author: str | None = None
    paths: tuple[str, ...] = field(default_factory=tuple)
    group: Literal["day", "week", "month"] = "month"
    limit: int | None = None
    base: str | None = None
    stale_days: int = 90

    def __post_init__(self):
        if self.command not in COMMANDS:
            raise ValueError("Unknown report command.")
        if self.revision is not None and self.all_refs:
            raise ValueError("Choose a revision or all refs, not both.")
        if self.since and self.until and self.since > self.until:
            raise ValueError("--since must not be after --until.")
        if self.limit is not None and self.limit < 1:
            raise ValueError("Limit must be positive.")
        if self.group not in ("day", "week", "month"):
            raise ValueError("Invalid activity group.")
        if self.author is not None and not self.author.strip():
            raise ValueError("Author filter must not be blank.")
        if self.stale_days < 1:
            raise ValueError("Stale days must be positive.")
        if self.base is not None and self.command not in ("compare", "branches"):
            raise ValueError("Base revision is only supported by compare and branches.")
        if self.command == "compare" and not self.base:
            raise ValueError("Compare requires --base.")
        if self.command in LOCAL_ONLY and any((self.all_refs,self.since,self.until,self.author,self.paths)):
            raise ValueError("This command does not accept history filters.")
        if self.command in ("refs","releases") and self.revision is not None:
            raise ValueError("This command does not accept a revision.")
        if self.command in ("engineering", "comprehensive") and any((self.all_refs,self.author,self.paths)):
            raise ValueError("Engineering and comprehensive metrics accept date filters only.")
        object.__setattr__(self, "paths", tuple(dict.fromkeys(normalize_path(p) for p in self.paths)))


def build_report(repo: Repository, options: ReportOptions, *, remote_metadata: dict | None = None, engineering_data: dict | None = None) -> dict:
    """Return the versioned JSON-compatible report; never print or write files."""
    from dataclasses import asdict

    snapshot = repo.resolve(options.revision) if options.revision is not None else repo.head
    if options.command == "comprehensive":
        result = comprehensive.collect(repo, snapshot, options, engineering_data)
    elif options.command == "refs":
        result = [asdict(ref) for ref in repo.refs()]
    elif options.command == "branches":
        result = advanced.branches(repo, options.base or snapshot, stale_days=options.stale_days)
    elif options.command == "releases":
        result = advanced.releases(repo)
    elif options.command == "compare":
        if snapshot is None:
            raise ValueError("Comparison target is unavailable.")
        result = advanced.compare(repo, options.base, snapshot)
    elif options.command == "engineering":
        result = engineering_data if engineering_data is not None else {
            key: {"available": False, "metrics": None, "reason": "requires_github"}
            for key in ("pull_requests", "issues", "workflows")}
    else:
        commits = repo.commits(snapshot if options.revision is not None else None,
                               paths=options.paths, all_refs=options.all_refs)
        commits = analytics.select(commits, options.since, options.until)
        if options.author is not None:
            needle = options.author.casefold()
            commits = [c for c in commits if needle in c.name.casefold() or needle in c.email.casefold()]
        if options.command == "overview":
            result = analytics.overview(commits)
            if options.all_refs:
                result.update(tracked_files=None, symlinks=None, submodules=None)
            elif snapshot is None:
                result.update(tracked_files=0, symlinks=0, submodules=0)
            else:
                result.update(repo.tree_stats(snapshot, options.paths))
        elif options.command == "contributors":
            result = analytics.contributors(commits)
        elif options.command == "activity":
            result = analytics.activity(commits, options.group)
        elif options.command == "hotspots":
            result = advanced.hotspots(repo, commits, options.paths)
        elif options.command == "health":
            result = advanced.health(commits)
        else:
            result = analytics.churn(repo, commits, paths=options.paths)
    if isinstance(result, list) and options.limit is not None:
        result = result[:options.limit]
    context = {"source": "github" if remote_metadata is not None else "local",
               "github_metadata": remote_metadata,
               "ref_counts": None}
    if options.command == "overview" and remote_metadata is None:
        refs = repo.refs()
        context["ref_counts"] = {
            "local_branches": sum(r.name.startswith("refs/heads/") for r in refs),
            "remote_tracking_branches": sum(r.name.startswith("refs/remotes/") and not r.symbolic_target for r in refs),
            "tags": sum(r.name.startswith("refs/tags/") for r in refs)}
    return {"context": context, "schema_version": 2 if options.command == "comprehensive" else 1, "command": options.command, "shallow": repo.shallow,
            "head": repo.head, "scope": {"revision": options.revision,
            "resolved_revision": None if options.all_refs or options.command in ("refs", "releases") else snapshot,
            "all_refs": options.all_refs, "since": options.since.isoformat() if options.since else None,
            "until": options.until.isoformat() if options.until else None,
            "author": options.author, "paths": list(options.paths),
            "group": options.group if options.command in ("activity", "comprehensive") else None,
            "limit": options.limit, "base": options.base,
            "stale_days": options.stale_days if options.command == "branches" else None}, "result": result}
