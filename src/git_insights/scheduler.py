"""Persistent scan policies and signed-event invalidation for the SQLite reference."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from typing import Callable

from .control import ControlPlane, ControlError, CapacityError, decode_options, _options
from .github import GitHubError
from .reports import ReportOptions, LOCAL_ONLY
from .webhooks import verify_delivery

SCHEMA = """
CREATE TABLE IF NOT EXISTS schedules (
 id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, repository_id INTEGER NOT NULL,
 actor INTEGER NOT NULL REFERENCES users(id), options TEXT NOT NULL,
 interval_seconds INTEGER NOT NULL, push_enabled INTEGER NOT NULL,
 next_at REAL NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
 claim_hash TEXT, claim_until REAL, last_revision TEXT, last_job TEXT,
 FOREIGN KEY(workspace_id,repository_id) REFERENCES repositories(workspace_id,repository_id)
 ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS schedule_due ON schedules(enabled,next_at);
"""


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Scheduler:
    def __init__(self, control: ControlPlane):
        self.control = control
        with control._transaction() as db:
            db.executescript(SCHEMA)

    def create(self, actor, workspace, repository, options: ReportOptions,
               authorize: Callable, *, interval_seconds=86400, on_push=False):
        if type(interval_seconds) is not int or not 900 <= interval_seconds <= 30*86400:
            raise ValueError("Schedule interval must be between 15 minutes and 30 days.")
        if type(on_push) is not bool or options.revision is not None:
            raise ValueError("Schedules follow the current default branch.")
        # Validate options using a dummy SHA; replace only after verified resolution.
        raw = _options(options,"0"*40)
        with self.control._transaction() as db:
            self.control._member(db,actor,workspace,("owner","member"))
            repo = self.control._repository(db,workspace,repository)
        self.control._check_access(actor,repo,authorize)
        sid = secrets.token_hex(16)
        with self.control._transaction() as db:
            self.control._member(db,actor,workspace,("owner","member"))
            current = self.control._repository(db,workspace,repository)
            if current["installation_id"] != repo["installation_id"]:
                raise ControlError("Repository unavailable.")
            if db.execute("SELECT count(*) FROM schedules WHERE workspace_id=? AND enabled=1",(workspace,)).fetchone()[0]>=50:
                raise CapacityError("Schedule capacity reached.")
            db.execute("INSERT INTO schedules(id,workspace_id,repository_id,actor,options,"
                       "interval_seconds,push_enabled,next_at) VALUES (?,?,?,?,?,?,?,?)",
                       (sid,workspace,repository,actor,raw,interval_seconds,int(on_push),self.control.clock()))
        return sid

    def disable(self, actor, workspace, schedule):
        with self.control._transaction() as db:
            role = self.control._member(db,actor,workspace,("owner","member"))
            row = db.execute("SELECT actor FROM schedules WHERE workspace_id=? AND id=?",
                             (workspace,schedule)).fetchone()
            if not row or (role!="owner" and row["actor"]!=actor):
                raise ControlError("Schedule unavailable.")
            db.execute("UPDATE schedules SET enabled=0,claim_hash=NULL,claim_until=NULL WHERE id=?",(schedule,))

    def claim(self):
        with self.control._transaction() as db:
            now = self.control.clock()
            # Stop recurring work when local membership no longer permits dispatch.
            db.execute("UPDATE schedules SET enabled=0,claim_hash=NULL,claim_until=NULL WHERE NOT EXISTS "
                       "(SELECT 1 FROM members m WHERE m.workspace_id=schedules.workspace_id "
                       "AND m.user_id=schedules.actor AND m.role IN ('owner','member'))")
            row = db.execute("SELECT s.*,r.installation_id FROM schedules s JOIN repositories r "
                             "ON r.workspace_id=s.workspace_id AND r.repository_id=s.repository_id "
                             "WHERE s.enabled=1 AND r.active=1 AND s.next_at<=? "
                             "AND (s.claim_until IS NULL OR s.claim_until<=?) ORDER BY s.next_at,s.id LIMIT 1",
                             (now,now)).fetchone()
            if not row:
                return None
            lease = secrets.token_urlsafe(32)
            db.execute("UPDATE schedules SET claim_hash=?,claim_until=? WHERE id=?",
                       (digest(lease),now+120,row["id"]))
            return {**dict(row),"lease":lease}

    def _complete(self, item, *, revision=None, delay=None, disable=False):
        """Commit dispatch and schedule advancement together; no duplicate crash window."""
        with self.control._transaction() as db:
            now = self.control.clock()
            row = db.execute("SELECT * FROM schedules WHERE id=? AND enabled=1 AND claim_hash=? AND claim_until>?",
                             (item["id"],digest(item["lease"]),now)).fetchone()
            if not row:
                return None
            if disable:
                db.execute("UPDATE schedules SET enabled=0,claim_hash=NULL,claim_until=NULL WHERE id=?",(row["id"],))
                return None
            if delay is not None:
                db.execute("UPDATE schedules SET next_at=?,claim_hash=NULL,claim_until=NULL WHERE id=?",
                           (now+delay,row["id"]))
                return None
            self.control._member(db,row["actor"],row["workspace_id"],("owner","member"))
            repo = self.control._repository(db,row["workspace_id"],row["repository_id"])
            if repo["installation_id"] != item["installation_id"]:
                raise ControlError("Repository unavailable.")
            from dataclasses import replace
            opts = replace(decode_options(row["options"]),revision=revision)
            raw = _options(opts,revision)
            # Reuse complete immutable Git-history reports, never mutable GitHub engineering data.
            # A failed/cancelled previous scan must not prevent a fresh attempt.
            states = ("queued","running") if opts.command in ("engineering", "comprehensive") else ("queued","running","succeeded")
            marks = ",".join("?" for _ in states)
            existing = db.execute("SELECT id FROM jobs WHERE workspace_id=? AND repository_id=? "
                                  "AND requested_by=? AND revision=? AND options=? AND status IN ("+marks+") "
                                  "ORDER BY created_at DESC LIMIT 1",
                                  (row["workspace_id"],row["repository_id"],row["actor"],revision,raw,*states)).fetchone()
            job = existing["id"] if existing else secrets.token_hex(16)
            if not existing:
                self.control._capacity(db,row["workspace_id"],row["actor"])
                db.execute("INSERT INTO jobs(id,workspace_id,repository_id,requested_by,revision,options,status,"
                           "created_at,updated_at) VALUES (?,?,?,?,?,?,'queued',?,?)",
                           (job,row["workspace_id"],row["repository_id"],row["actor"],revision,raw,now,now))
            db.execute("UPDATE schedules SET last_revision=?,last_job=?,next_at=?,claim_hash=NULL,claim_until=NULL WHERE id=?",
                       (revision,job,now+row["interval_seconds"],row["id"]))
            return job

    def tick(self, authorize: Callable, resolve: Callable, *, limit=20):
        """Trusted dispatcher: resolve current default-branch SHA via authoritative GitHub access."""
        if not 1 <= limit <= 100:
            raise ValueError("Invalid scheduler batch size.")
        jobs=[]
        for _ in range(limit):
            item=self.claim()
            if item is None:
                break
            try:
                repo=self.control._check_access(item["actor"],item,authorize)
                revision=resolve(item["actor"],repo)
                if not isinstance(revision,str) or not re.fullmatch(r"[0-9a-f]{40}",revision):
                    raise ControlError("Invalid resolved revision.")
                job=self._complete(item,revision=revision)
                if job:
                    jobs.append(job)
            except CapacityError:
                self._complete(item,delay=300)
            except ControlError:
                self._complete(item,disable=True)
            except GitHubError as exc:
                # 401 may require renewed login. Rate-limited 403 is not a permission denial.
                if exc.status in (401,403,404) and exc.retry_after is None:
                    self._complete(item,disable=True)
                else:
                    delay=max(60,min(86400,exc.retry_after or 300))
                    self._complete(item,delay=delay)
        return jobs

    def webhook(self, body: bytes, headers: dict[str,str], secret: bytes):
        """Verify raw signature and atomically deduplicate + apply conservative invalidation."""
        delivery=verify_delivery(body,headers,secret)
        obj=json.loads(body)
        iid=delivery.installation_id
        with self.control._transaction() as db:
            if db.execute("SELECT 1 FROM deliveries WHERE id=? OR digest=?",
                          (delivery.id,delivery.body_sha256)).fetchone():
                return False
            db.execute("INSERT INTO deliveries VALUES (?,?,?)",
                       (delivery.id,delivery.body_sha256,self.control.clock()))
            # Signed payload shape is checked in addition to unsigned event headers.
            if delivery.event=="installation" and delivery.action in ("deleted","suspend") and iid:
                db.execute("DELETE FROM repositories WHERE installation_id=?",(iid,))
            elif delivery.event=="installation_repositories" and delivery.action=="removed" and iid:
                for row in obj.get("repositories_removed",[]):
                    db.execute("DELETE FROM repositories WHERE installation_id=? AND repository_id=?",(iid,row["id"]))
            elif delivery.event=="repository" and delivery.action in ("deleted","transferred","privatized") and iid:
                row=obj.get("repository",{})
                if type(row.get("id")) is int:
                    db.execute("DELETE FROM repositories WHERE installation_id=? AND repository_id=?",(iid,row["id"]))
            elif delivery.event=="push" and iid and obj.get("deleted") is False:
                row=obj.get("repository",{})
                # Only default branch pushes trigger default branch schedules.
                if type(row.get("id")) is int and obj.get("ref")=="refs/heads/"+str(row.get("default_branch","")):
                    db.execute("UPDATE schedules SET next_at=MIN(next_at,?) WHERE enabled=1 AND push_enabled=1 "
                               "AND repository_id=? AND workspace_id IN (SELECT workspace_id FROM repositories "
                               "WHERE installation_id=? AND repository_id=?)",
                               (self.control.clock(),row["id"],iid,row["id"]))
            elif delivery.event=="github_app_authorization" and delivery.action=="revoked":
                sender=obj.get("sender",{})
                user=sender.get("id")
                if type(user) is int and user>0:
                    db.execute("UPDATE schedules SET enabled=0,claim_hash=NULL,claim_until=NULL WHERE actor=?",(user,))
                    db.execute("UPDATE jobs SET status='cancelled',lease_hash=NULL,lease_until=NULL,updated_at=? "
                               "WHERE requested_by=? AND status IN ('queued','running')",(self.control.clock(),user))
                    # SessionStore may use the same database; separate stores need a revocation adapter.
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'").fetchone():
                        db.execute("DELETE FROM sessions WHERE user_id=?",(user,))
            return True
