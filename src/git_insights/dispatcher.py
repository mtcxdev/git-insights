"""Trusted dispatcher reference; deployment supplies actor credentials and hard isolation."""
from __future__ import annotations

from .control import ControlError
from .github import GitHubError
from .scan import scan, ScanCancelled, ScanError, ScanLimits


def dispatch_one(control, github, user_token, *, scan_fn=scan, limits=ScanLimits()):
    """Claim one job, obtain a fresh actor grant, scan and publish under a live lease.

    user_token(actor) must return a valid GitHub user access token, refreshing
    under a shared lock where necessary. Never use a job-supplied credential.
    """
    item=control.claim(lease_seconds=min(900,limits.seconds+90))
    if item is None:
        return False
    job,lease=item["id"],item["lease"]
    active=lambda:control.lease_active(job,lease)
    try:
        actor=item["requested_by"]
        token=user_token(actor)
        repo=github.authorize(token,actor,item["installation_id"],item["repository_id"])
        permissions=("contents","pull_requests","issues","actions") if item["command"]=="engineering" else ("contents",)
        grant=github.issue_scan_token(token,actor,repo.installation_id,repo.repository_id,permissions=permissions, **({"optional_permissions": ("pull_requests", "issues", "actions")} if item["command"] == "comprehensive" else {}))
        if not active():
            return True
        result=scan_fn(repo,grant,item["revision"],item["options"],limits=limits,cancelled=lambda:not active())
        if active():
            github.authorize(user_token(actor),actor,repo.installation_id,repo.repository_id)
            control.finish(job,lease,report=result)
    except GitHubError as exc:
        if active():
            if exc.retry_after is not None or exc.status in (429,500,502,503,504):
                control.retry(job,lease,delay=max(1,min(86400,exc.retry_after or 60)))
            else:
                control.finish(job,lease,error_code="authorization" if exc.status in (401,403,404) else "unavailable")
    except ScanCancelled:
        if active():
            control.finish(job,lease,error_code="cancelled")
    except (ScanError,ControlError,ValueError):
        if active():
            control.finish(job,lease,error_code="scan_failed")
    return True
