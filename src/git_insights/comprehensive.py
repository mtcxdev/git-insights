"""Version 2 evidence: deterministic, bounded, read-only snapshot collectors."""
from datetime import datetime, timezone

from . import analytics, advanced
from .repository import GitError
from .static_inspection import collect_static, STATIC_SECTIONS

COMMAND = "comprehensive"
CORE_SECTIONS = ("overview", "contributors", "activity", "churn", "hotspots", "health", "engineering")
SECTIONS = CORE_SECTIONS + STATIC_SECTIONS
ENGINEERING = ("pull_requests", "issues", "workflows")
ROW_LIMIT = 100
TEXT_LIMIT = 512
STATUSES = frozenset(("complete", "partial", "unavailable", "not_applicable"))


def bounded_rows(rows, limit):
    # Keep counts for all rows, but bound the evidence payload. Never claim the
    # returned subset is a complete list. Oversized identifiers are omitted.
    safe = []
    for row in rows:
        if any(isinstance(value, str) and len(value.encode("utf-8")) > TEXT_LIMIT
               for value in row.values()):
            continue
        if len(safe) < limit:
            safe.append(row)
    return {"rows": safe, "total_rows": len(rows), "returned_rows": len(safe)}


def collect(repo, snapshot, options, engineering_data=None):
    observed = datetime.now(timezone.utc).isoformat()
    sections = {}
    limit = min(options.limit or ROW_LIMIT, ROW_LIMIT)

    def section(name, metrics, reason=None, status="complete", source="git"):
        sections[name] = {"evidence_id": "git-insights:" + name, "source": source,
                          "observed_at": observed, "status": status,
                          "reason": reason, "metrics": metrics}

    def rows(name, values):
        metrics = bounded_rows(values, limit)
        partial = metrics["returned_rows"] != metrics["total_rows"] or repo.shallow
        reason = ("row_or_text_limit" if metrics["returned_rows"] != metrics["total_rows"]
                  else "shallow_history" if repo.shallow else None)
        section(name, metrics, reason, "partial" if partial else "complete")

    # One log traversal. The selected revision is immutable; no worktree is read.
    commits = analytics.select(repo.commits(snapshot), options.since, options.until)
    history_status = "partial" if repo.shallow else "complete"
    history_reason = "shallow_history" if repo.shallow else None
    overview = analytics.overview(commits)
    try:
        overview.update(repo.tree_stats(snapshot) if snapshot else
                        {"tracked_files": 0, "symlinks": 0, "submodules": 0})
        section("overview", overview, history_reason, history_status)
    except GitError:
        overview.update(tracked_files=None, symlinks=None, submodules=None)
        section("overview", overview, "tree_unavailable", "partial")
    # Do not retain author email addresses in the comprehensive evidence.
    rows("contributors", [{"name": r["name"], "commits": r["commits"]}
                          for r in analytics.contributors(commits)])
    rows("activity", analytics.activity(commits, options.group))
    section("health", advanced.health(commits), history_reason, history_status)
    try:
        # Churn and hotspots share one diff traversal; never clone or diff twice.
        changes = analytics.churn(repo, commits)
        rows("churn", changes)
        hot = [dict(row, churn=row["added"] + row["deleted"]) for row in changes]
        hot.sort(key=lambda row: (-row["commits"], -row["churn"], row["path"]))
        rows("hotspots", hot)
    except GitError:
        for name in ("churn", "hotspots"):
            section(name, None, "diff_unavailable_or_budget_exceeded", "unavailable")
    engineering_data = engineering_data or {
        name: {"available": False, "metrics": None, "reason": "requires_github"}
        for name in ENGINEERING}
    available = sum(engineering_data[name]["available"] is True for name in ENGINEERING)
    section("engineering", engineering_data,
            None if available == 3 else "some_github_data_unavailable" if available else "github_data_unavailable",
            "complete" if available == 3 else "partial" if available else "unavailable",
            "github_api")
    for name, (status, reason, metrics) in collect_static(repo, snapshot).items():
        section(name, metrics, reason, status, "git_tree")
    return {"sections": {name: sections[name] for name in SECTIONS},
            "coverage": {"status": "complete" if all(s["status"] == "complete" for s in sections.values()) else "partial",
                         "scope": "reachable_history_at_revision", "row_limit": limit,
                         "not_collected": ["resolved_dependency_graph", "dependency_advisories", "full_security_audit", "test_execution", "branch_and_release_inventory", "readme_content_interpretation"]}}


def valid_comprehensive(report, revision, repository_id=None):
    if not isinstance(report, dict) or report.get("schema_version") != 2 or report.get("command") != COMMAND:
        return False
    scope, result, context = (report.get(k) for k in ("scope", "result", "context"))
    if not isinstance(scope, dict) or scope.get("resolved_revision") != revision or type(report.get("shallow")) is not bool:
        return False
    if repository_id is not None:
        metadata = context.get("github_metadata") if isinstance(context, dict) else None
        if not isinstance(metadata, dict) or metadata.get("repository_id") != repository_id:
            return False
    if not isinstance(result, dict):
        return False
    sections, coverage = result.get("sections"), result.get("coverage")
    if not isinstance(sections, dict) or set(sections) not in (set(CORE_SECTIONS), set(SECTIONS)) or not isinstance(coverage, dict):
        return False
    if coverage.get("scope") != "reachable_history_at_revision" or coverage.get("status") not in ("complete", "partial"):
        return False
    for name, section in sections.items():
        if not isinstance(section, dict) or section.get("evidence_id") != "git-insights:" + name:
            return False
        status = section.get("status")
        if status not in STATUSES or section.get("source") != ("github_api" if name == "engineering" else "git_tree" if name in STATIC_SECTIONS else "git"):
            return False
        if not isinstance(section.get("observed_at"), str) or "metrics" not in section:
            return False
        metrics = section["metrics"]
        if status in ("complete", "partial") and not isinstance(metrics, dict):
            return False
        if name in ("contributors", "activity", "churn", "hotspots") and isinstance(metrics, dict):
            rows = metrics.get("rows")
            total, returned = metrics.get("total_rows"), metrics.get("returned_rows")
            if not isinstance(rows, list) or len(rows) > ROW_LIMIT or any(not isinstance(row, dict) for row in rows):
                return False
            if type(total) is not int or type(returned) is not int or not total >= returned == len(rows):
                return False
            if status == "complete" and total != returned:
                return False
    return (coverage["status"] == "complete") == all(s["status"] == "complete" for s in sections.values())
