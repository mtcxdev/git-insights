"""Portable SQLite control-plane reference; all public reads require actor scope.

Use a trusted server-side actor identity from a verified session, never a client
supplied user ID. No GitHub credentials are stored in workspace or job records.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Callable

from .github_app import AuthorizedRepository, Identity, positive_id
from .reports import ReportOptions, LOCAL_ONLY
from .comprehensive import valid_comprehensive


class ControlError(Exception):
    pass


class CapacityError(ControlError):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, login TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspaces (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
 workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
 user_id INTEGER NOT NULL REFERENCES users(id),
 role TEXT NOT NULL CHECK(role IN ('owner','member','viewer')),
 PRIMARY KEY(workspace_id,user_id)
);
CREATE TABLE IF NOT EXISTS repositories (
 workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
 repository_id INTEGER NOT NULL, installation_id INTEGER NOT NULL,
 full_name TEXT NOT NULL, private INTEGER NOT NULL CHECK(private IN (0,1)),
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 PRIMARY KEY(workspace_id,repository_id)
);
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, repository_id INTEGER NOT NULL,
 requested_by INTEGER NOT NULL REFERENCES users(id), revision TEXT NOT NULL,
 options TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN
 ('queued','running','succeeded','failed','cancelled')),
 created_at REAL NOT NULL, updated_at REAL NOT NULL,
 lease_hash TEXT, lease_until REAL, error_code TEXT,
 FOREIGN KEY(workspace_id,repository_id) REFERENCES repositories(workspace_id,repository_id)
 ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status,created_at);
CREATE INDEX IF NOT EXISTS jobs_workspace ON jobs(workspace_id,repository_id,created_at);
CREATE TABLE IF NOT EXISTS reports (
 job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
 payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_budget (
 actor INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 bucket INTEGER NOT NULL, requests INTEGER NOT NULL, PRIMARY KEY(actor,bucket)
);
CREATE INDEX IF NOT EXISTS api_budget_expiry ON api_budget(bucket);
CREATE TABLE IF NOT EXISTS deliveries (
 id TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE, created_at REAL NOT NULL
);
"""


def _name(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 100 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("Invalid workspace name.")
    return value


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _options(options: ReportOptions, revision: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("A full commit SHA is required.")
    if options.all_refs or options.command in LOCAL_ONLY or options.revision not in (None, revision):
        raise ValueError("Unsupported remote report scope.")
    values = asdict(options)
    values["revision"] = revision
    for key in ("since", "until"):
        if values[key]:
            values[key] = values[key].isoformat()
    raw = json.dumps(values, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if len(raw) > 16384:
        raise ValueError("Scan options exceed their size limit.")
    return raw


def decode_options(raw: str) -> ReportOptions:
    values = json.loads(raw)
    for key in ("since", "until"):
        if values[key]:
            values[key] = date.fromisoformat(values[key])
    values["paths"] = tuple(values["paths"])
    return ReportOptions(**values)


class ControlPlane:
    def __init__(self, path: str | Path, *, clock: Callable = time.time):
        self.path = str(path)
        if self.path == ":memory:":
            raise ValueError("Control plane requires persistent storage.")
        self.clock = clock
        with self._transaction() as db:
            db.executescript(SCHEMA)
        with self._transaction() as db:
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
            for name, definition in (("attempts", "INTEGER NOT NULL DEFAULT 0"),
                                     ("not_before", "REAL NOT NULL DEFAULT 0")):
                if name not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN " + name + " " + definition)
            db.execute("CREATE INDEX IF NOT EXISTS jobs_active_actor ON jobs(requested_by,status)")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_retention ON jobs(status,updated_at)")

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def register_identity(self, identity: Identity) -> None:
        """Call only after successful GitHub identity verification."""
        positive_id(identity.id)
        with self._transaction() as db:
            db.execute("INSERT INTO users VALUES (?,?) ON CONFLICT(id) DO UPDATE SET login=excluded.login",
                       (identity.id, identity.login))

    def _member(self, db, actor: int, workspace: str, roles=("owner","member","viewer")):
        row = db.execute("SELECT role FROM members WHERE workspace_id=? AND user_id=?",
                         (workspace, actor)).fetchone()
        if row is None or row["role"] not in roles:
            raise ControlError("Workspace unavailable.")
        return row["role"]

    def create_workspace(self, actor: int, name: str) -> str:
        name = _name(name)
        wid = secrets.token_hex(16)
        with self._transaction() as db:
            if not db.execute("SELECT 1 FROM users WHERE id=?", (actor,)).fetchone():
                raise ControlError("Unknown identity.")
            if db.execute("SELECT count(*) FROM members WHERE user_id=? AND role='owner'",(actor,)).fetchone()[0]>=20:
                raise CapacityError("Workspace capacity reached.")
            db.execute("INSERT INTO workspaces VALUES (?,?,?)", (wid, name, self.clock()))
            db.execute("INSERT INTO members VALUES (?,?,?)", (wid, actor, "owner"))
        return wid

    def workspaces(self, actor: int) -> list[dict]:
        with self._transaction() as db:
            return [dict(r) for r in db.execute(
                "SELECT w.*,m.role FROM workspaces w JOIN members m ON m.workspace_id=w.id "
                "WHERE m.user_id=? ORDER BY w.created_at,w.id", (actor,))]

    def add_member(self, actor: int, workspace: str, user: int, role: str) -> None:
        if role not in ("member","viewer"):
            raise ValueError("Only member or viewer roles may be assigned.")
        with self._transaction() as db:
            self._member(db, actor, workspace, ("owner",))
            if not db.execute("SELECT 1 FROM users WHERE id=?", (user,)).fetchone():
                raise ControlError("Unknown identity.")
            current = db.execute("SELECT role FROM members WHERE workspace_id=? AND user_id=?",
                                 (workspace,user)).fetchone()
            if current and current["role"] == "owner":
                raise ControlError("Cannot change the workspace owner.")
            db.execute("INSERT INTO members VALUES (?,?,?) ON CONFLICT(workspace_id,user_id) "
                       "DO UPDATE SET role=excluded.role", (workspace,user,role))
            if role == "viewer":
                self._cancel_actor_jobs(db,workspace,user)

    def _cancel_actor_jobs(self, db, workspace, user):
        db.execute("UPDATE jobs SET status='cancelled',lease_hash=NULL,lease_until=NULL,updated_at=? "
                   "WHERE workspace_id=? AND requested_by=? AND status IN ('queued','running')",
                   (self.clock(),workspace,user))

    def remove_member(self, actor: int, workspace: str, user: int) -> None:
        with self._transaction() as db:
            self._member(db,actor,workspace,("owner",))
            row = db.execute("SELECT role FROM members WHERE workspace_id=? AND user_id=?",
                             (workspace,user)).fetchone()
            if row and row["role"] == "owner":
                raise ControlError("Cannot remove workspace owner.")
            db.execute("DELETE FROM members WHERE workspace_id=? AND user_id=?",(workspace,user))
            self._cancel_actor_jobs(db,workspace,user)

    @staticmethod
    def _check_access(actor, repo, authorize):
        """Authorize callback must revalidate the actor's GitHub user token."""
        verified = authorize(actor, repo["installation_id"], repo["repository_id"])
        if (not isinstance(verified, AuthorizedRepository)
                or verified.installation_id != repo["installation_id"]
                or verified.repository_id != repo["repository_id"]):
            raise ControlError("Repository unavailable.")
        return verified

    def connect_repository(self, actor: int, workspace: str, installation: int,
                           repository: int, authorize: Callable) -> None:
        positive_id(installation)
        positive_id(repository)
        with self._transaction() as db:
            self._member(db,actor,workspace,("owner","member"))
        verified = self._check_access(actor,{"installation_id":installation,
                                           "repository_id":repository},authorize)
        with self._transaction() as db:
            self._member(db,actor,workspace,("owner","member"))
            old = db.execute("SELECT * FROM repositories WHERE workspace_id=? AND repository_id=?",
                             (workspace,repository)).fetchone()
            if not old and db.execute("SELECT count(*) FROM repositories WHERE workspace_id=?",(workspace,)).fetchone()[0]>=100:
                raise CapacityError("Repository capacity reached.")
            if old and old["installation_id"] != installation:
                raise ControlError("Disconnect the previous installation before reconnecting.")
            db.execute("INSERT INTO repositories(workspace_id,repository_id,installation_id,full_name,private) "
                       "VALUES (?,?,?,?,?) ON CONFLICT(workspace_id,repository_id) DO UPDATE SET "
                       "full_name=excluded.full_name,private=excluded.private,active=1",
                       (workspace,repository,installation,verified.full_name,int(verified.private)))

    def _repository(self, db, workspace, repository):
        row = db.execute("SELECT * FROM repositories WHERE workspace_id=? AND repository_id=? AND active=1",
                         (workspace,repository)).fetchone()
        if row is None:
            raise ControlError("Repository unavailable.")
        return dict(row)

    def repositories(self, actor: int, workspace: str, authorize: Callable) -> list[dict]:
        with self._transaction() as db:
            self._member(db,actor,workspace)
            rows = [dict(r) for r in db.execute("SELECT * FROM repositories WHERE workspace_id=? "
                    "AND active=1 ORDER BY full_name",(workspace,))]
        result = []
        for row in rows:
            # Authorization errors propagate: no cached metadata leaks on API failure.
            verified = self._check_access(actor,row,authorize)
            with self._transaction() as db:
                self._member(db,actor,workspace)
                current = self._repository(db,workspace,row["repository_id"])
                if current["installation_id"] != verified.installation_id:
                    raise ControlError("Repository unavailable.")
            result.append({"repository_id":verified.repository_id,
                           "installation_id":verified.installation_id,
                           "full_name":verified.full_name,"private":verified.private})
        return result

    def enqueue(self, actor: int, workspace: str, repository: int, revision: str,
                options: ReportOptions, authorize: Callable) -> str:
        raw = _options(options,revision)
        with self._transaction() as db:
            self._member(db,actor,workspace,("owner","member"))
            repo = self._repository(db,workspace,repository)
        self._check_access(actor,repo,authorize)
        jid = secrets.token_hex(16)
        with self._transaction() as db:
            self._member(db,actor,workspace,("owner","member"))
            current = self._repository(db,workspace,repository)
            if current["installation_id"] != repo["installation_id"]:
                raise ControlError("Repository unavailable.")
            now = self.clock()
            duplicate = db.execute("SELECT id FROM jobs WHERE workspace_id=? AND repository_id=? "
                                   "AND requested_by=? AND revision=? AND options=? "
                                   "AND status IN ('queued','running') ORDER BY created_at LIMIT 1",
                                   (workspace,repository,actor,revision,raw)).fetchone()
            if duplicate:
                return duplicate["id"]
            self._capacity(db,workspace,actor)
            db.execute("INSERT INTO jobs(id,workspace_id,repository_id,requested_by,revision,options,status,"
                       "created_at,updated_at) VALUES (?,?,?,?,?,?,'queued',?,?)",
                       (jid,workspace,repository,actor,revision,raw,now,now))
        return jid

    @staticmethod
    def _capacity(db,workspace,actor):
        active = "status IN ('queued','running')"
        for where, args, limit in (("workspace_id=?", (workspace,), 50),
                                   ("requested_by=?", (actor,), 30), ("1=1", (), 1000)):
            if db.execute("SELECT count(*) FROM jobs WHERE "+active+" AND "+where,args).fetchone()[0] >= limit:
                raise CapacityError("Scan queue capacity reached.")

    def consume_request(self, actor: int, *, limit=120) -> bool:
        if type(limit) is not int or not 1 <= limit <= 10000:
            raise ValueError("Invalid request budget.")
        with self._transaction() as db:
            bucket = int(self.clock()) // 60
            row = db.execute("INSERT INTO api_budget VALUES(?,?,1) ON CONFLICT(actor,bucket) "
                             "DO UPDATE SET requests=MIN(requests+1,?) RETURNING requests",
                             (actor,bucket,limit+1)).fetchone()
            return row[0] <= limit

    def maintain(self, *, retention_days=30, limit=100):
        if not 1<=retention_days<=365 or not 1<=limit<=500:
            raise ValueError("Invalid retention policy.")
        with self._transaction() as db:
            now=self.clock()
            db.execute("DELETE FROM api_budget WHERE bucket<?",(int(now)//60-60,))
            db.execute("UPDATE jobs SET status='failed',error_code='queue_expired',updated_at=? "
                       "WHERE status='queued' AND created_at<=?",(now,now-86400))
            db.execute("UPDATE jobs SET status='failed',error_code='lease_expired',lease_hash=NULL,"
                       "lease_until=NULL,updated_at=? WHERE status='running' AND lease_until<=?",(now,now))
            return db.execute("DELETE FROM jobs WHERE id IN (SELECT id FROM jobs WHERE status IN "
                              "('succeeded','failed','cancelled') AND updated_at<=? ORDER BY updated_at,id LIMIT ?)",
                              (now-retention_days*86400,limit)).rowcount

    def _job(self, db, workspace, job):
        row = db.execute("SELECT * FROM jobs WHERE workspace_id=? AND id=?",(workspace,job)).fetchone()
        if row is None:
            raise ControlError("Job unavailable.")
        return dict(row)

    @staticmethod
    def _public_job(row):
        return {**{k:v for k,v in row.items() if k not in ("lease_hash","lease_until","options")},
                "command": decode_options(row["options"]).command}

    def list_jobs(self, actor, workspace, authorize, *, limit=100):
        if not 1 <= limit <= 100:
            raise ValueError("Invalid job list limit.")
        repos = self.repositories(actor,workspace,authorize)
        ids = {r["repository_id"]:r["installation_id"] for r in repos}
        with self._transaction() as db:
            self._member(db,actor,workspace)
            rows = db.execute("SELECT j.* FROM jobs j JOIN repositories r ON "
                              "r.workspace_id=j.workspace_id AND r.repository_id=j.repository_id "
                              "WHERE j.workspace_id=? AND r.active=1 ORDER BY j.created_at DESC,j.id LIMIT ?",
                              (workspace,limit)).fetchall()
            result = []
            for row in rows:
                current = self._repository(db,workspace,row["repository_id"])
                if ids.get(row["repository_id"]) == current["installation_id"]:
                    result.append(self._public_job(dict(row)))
            return result

    def get_job(self, actor: int, workspace: str, job: str, authorize: Callable) -> dict:
        return self._read(actor,workspace,job,authorize,False)

    def get_report(self, actor: int, workspace: str, job: str, authorize: Callable) -> dict:
        return self._read(actor,workspace,job,authorize,True)

    def _read(self, actor, workspace, job, authorize, report):
        with self._transaction() as db:
            self._member(db,actor,workspace)
            row = self._job(db,workspace,job)
            repo = self._repository(db,workspace,row["repository_id"])
        self._check_access(actor,repo,authorize)
        with self._transaction() as db:
            self._member(db,actor,workspace)
            row = self._job(db,workspace,job)
            current = self._repository(db,workspace,row["repository_id"])
            if current["installation_id"] != repo["installation_id"]:
                raise ControlError("Repository unavailable.")
            if not report:
                return self._public_job(row)
            found = db.execute("SELECT payload FROM reports WHERE job_id=?",(job,)).fetchone()
            if row["status"] != "succeeded" or found is None:
                raise ControlError("Report unavailable.")
            return json.loads(found["payload"])

    def cancel(self, actor: int, workspace: str, job: str, authorize: Callable) -> None:
        # Access check before mutation, then repeat local membership and scope.
        row = self.get_job(actor,workspace,job,authorize)
        with self._transaction() as db:
            role = self._member(db,actor,workspace,("owner","member"))
            current = self._job(db,workspace,job)
            self._repository(db,workspace,current["repository_id"])
            if role != "owner" and row["requested_by"] != actor:
                raise ControlError("Job unavailable.")
            db.execute("UPDATE jobs SET status='cancelled',lease_hash=NULL,lease_until=NULL,updated_at=? "
                       "WHERE id=? AND workspace_id=? AND status IN ('queued','running')",
                       (self.clock(),job,workspace))

    def claim(self, *, lease_seconds: int = 360) -> dict | None:
        """Trusted dispatcher only; claim atomically and return opaque lease credential."""
        if not 1 <= lease_seconds <= 900:
            raise ValueError("Invalid lease duration.")
        with self._transaction() as db:
            now = self.clock()
            # No automatic retries yet: expired work is terminal, avoiding duplicate scans.
            db.execute("UPDATE jobs SET status='failed',error_code='lease_expired',lease_hash=NULL,"
                       "lease_until=NULL,updated_at=? WHERE status='running' AND lease_until<=?",(now,now))
            row = db.execute("SELECT j.* FROM jobs j JOIN repositories r ON r.workspace_id=j.workspace_id "
                             "AND r.repository_id=j.repository_id JOIN members m ON m.workspace_id=j.workspace_id "
                             "AND m.user_id=j.requested_by WHERE j.status='queued' AND r.active=1 "
                             "AND j.not_before<=? AND m.role IN ('owner','member') "
                             "AND (SELECT count(*) FROM jobs a WHERE a.workspace_id=j.workspace_id AND a.status='running')<2 "
                             "AND NOT EXISTS (SELECT 1 FROM jobs a WHERE a.workspace_id=j.workspace_id AND a.repository_id=j.repository_id AND a.status='running') "
                             "ORDER BY j.created_at,j.id LIMIT 1",(now,)).fetchone()
            if row is None:
                return None
            lease = secrets.token_urlsafe(32)
            db.execute("UPDATE jobs SET status='running',lease_hash=?,lease_until=?,updated_at=?,attempts=attempts+1 WHERE id=?",
                       (_hash(lease),now+lease_seconds,now,row["id"]))
            repo = self._repository(db,row["workspace_id"],row["repository_id"])
            return {**self._public_job(dict(row)), "status":"running","attempts":row["attempts"]+1,"lease":lease,
                    "options":decode_options(row["options"]), "installation_id":repo["installation_id"]}

    def _lease(self, db, job, lease):
        row = db.execute("SELECT * FROM jobs WHERE id=? AND status='running' AND lease_hash=? AND lease_until>?",
                         (job,_hash(lease),self.clock())).fetchone()
        if row is None:
            raise ControlError("Scan lease unavailable.")
        self._member(db,row["requested_by"],row["workspace_id"],("owner","member"))
        self._repository(db,row["workspace_id"],row["repository_id"])
        return dict(row)

    def leased_job(self, job: str, lease: str) -> dict:
        """Internal runner callback only; never expose options or leases to public clients."""
        with self._transaction() as db:
            row = self._lease(db,job,lease)
            repo = self._repository(db,row["workspace_id"],row["repository_id"])
            return {**self._public_job(row),"installation_id":repo["installation_id"]}

    def lease_active(self, job: str, lease: str) -> bool:
        with self._transaction() as db:
            try:
                self._lease(db,job,lease)
                return True
            except ControlError:
                return False

    def finish(self, job: str, lease: str, *, report: dict | None = None,
               error_code: str | None = None) -> None:
        if (report is None) == (error_code is None):
            raise ValueError("Supply exactly one report or error code.")
        if error_code is not None and error_code not in ("authorization","scan_failed","cancelled","unavailable"):
            raise ValueError("Unknown error code.")
        with self._transaction() as db:
            row = self._lease(db,job,lease)
            if report is not None:
                opts = decode_options(row["options"])
                if opts.command == "comprehensive":
                    if not valid_comprehensive(report, row["revision"], row["repository_id"]):
                        raise ControlError("Unexpected comprehensive scan evidence.")
                elif (report.get("schema_version") != 1 or report.get("command") != opts.command
                        or not isinstance(report.get("scope"),dict)
                        or report["scope"].get("resolved_revision") != row["revision"]):
                    raise ControlError("Unexpected scan report.")
                payload = json.dumps(report,ensure_ascii=True,separators=(",",":"))
                if len(payload) > 16*1024*1024:
                    raise ControlError("Report exceeds size limit.")
                db.execute("INSERT INTO reports VALUES (?,?)",(job,payload))
            db.execute("UPDATE jobs SET status=?,error_code=?,lease_hash=NULL,lease_until=NULL,updated_at=? WHERE id=?",
                       ("succeeded" if report is not None else ("cancelled" if error_code=="cancelled" else "failed"),
                        error_code,self.clock(),job))

    def retry(self, job: str, lease: str, *, delay: float, max_attempts: int = 3) -> bool:
        """Retry transient failures only; the caller classifies the failure."""
        import math
        if not math.isfinite(delay) or not 1 <= delay <= 86400 or not 1 <= max_attempts <= 5:
            raise ValueError("Invalid retry policy.")
        with self._transaction() as db:
            row = self._lease(db,job,lease)
            now = self.clock()
            if row["attempts"] >= max_attempts:
                db.execute("UPDATE jobs SET status='failed',error_code='unavailable',lease_hash=NULL,"
                           "lease_until=NULL,updated_at=? WHERE id=?",(now,job))
                return False
            db.execute("UPDATE jobs SET status='queued',error_code=NULL,lease_hash=NULL,lease_until=NULL,"
                       "not_before=?,updated_at=? WHERE id=?",(now+delay,now,job))
            return True

    def delete_workspace(self, actor, workspace):
        with self._transaction() as db:
            self._member(db,actor,workspace,("owner",))
            db.execute("DELETE FROM workspaces WHERE id=?",(workspace,))

    def delete_account(self, actor):
        """Delete owned workspaces and actor-created jobs; preserve other owners' workspaces."""
        positive_id(actor)
        with self._transaction() as db:
            db.execute("DELETE FROM workspaces WHERE id IN (SELECT workspace_id FROM members "
                       "WHERE user_id=? AND role='owner')",(actor,))
            db.execute("DELETE FROM jobs WHERE requested_by=?",(actor,))
            db.execute("DELETE FROM members WHERE user_id=?",(actor,))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schedules'").fetchone():
                db.execute("DELETE FROM schedules WHERE actor=?",(actor,))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'").fetchone():
                db.execute("DELETE FROM sessions WHERE user_id=?",(actor,))
            db.execute("DELETE FROM api_budget WHERE actor=?",(actor,))
            db.execute("DELETE FROM users WHERE id=?",(actor,))

    def operational_summary(self):
        """Aggregate counters only. Operator interface, not a public endpoint."""
        with self._transaction() as db:
            counts={r["status"]:r["n"] for r in db.execute("SELECT status,count(*) n FROM jobs GROUP BY status")}
            oldest=db.execute("SELECT min(created_at) FROM jobs WHERE status='queued'").fetchone()[0]
            return {"jobs":{s:counts.get(s,0) for s in ("queued","running","succeeded","failed","cancelled")},
                    "oldest_queue_seconds":max(0,int(self.clock()-oldest)) if oldest is not None else 0,
                    "reports":db.execute("SELECT count(*) FROM reports").fetchone()[0]}

    def disconnect(self, actor: int, workspace: str, repository: int) -> None:
        with self._transaction() as db:
            self._member(db,actor,workspace,("owner",))
            # Cascade removes all associated reports and jobs.
            db.execute("DELETE FROM repositories WHERE workspace_id=? AND repository_id=?",(workspace,repository))

    def invalidate(self, installation: int, repositories: tuple[int,...] | None = None) -> None:
        """Trusted verified-event handler: fail closed and delete derived data."""
        positive_id(installation)
        with self._transaction() as db:
            if repositories is None:
                db.execute("DELETE FROM repositories WHERE installation_id=?",(installation,))
            else:
                for rid in repositories:
                    positive_id(rid)
                    db.execute("DELETE FROM repositories WHERE installation_id=? AND repository_id=?",
                               (installation,rid))
