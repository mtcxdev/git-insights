
-- Additive orchestration; child jobs retain the existing lease and R2 lifecycle.
CREATE TABLE analysis_runs (
 id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
 actor INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 request_key TEXT NOT NULL, request_hash TEXT NOT NULL,
 created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, cancelled_at INTEGER,
 UNIQUE(workspace_id,actor,request_key)
);
CREATE TABLE analysis_items (
 run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
 repository_id INTEGER NOT NULL, installation_id INTEGER NOT NULL,
 position INTEGER NOT NULL, revision TEXT,
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','resolving','dispatched','failed','cancelled')),
 job_id TEXT UNIQUE REFERENCES jobs(id) ON DELETE SET NULL,
 claim_hash TEXT, claim_until INTEGER, next_at INTEGER NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0, error_code TEXT,
 PRIMARY KEY(run_id,repository_id), UNIQUE(run_id,position)
);
CREATE INDEX analysis_items_due ON analysis_items(state,next_at,claim_until);
CREATE INDEX analysis_runs_actor ON analysis_runs(actor,created_at);
CREATE INDEX analysis_runs_workspace ON analysis_runs(workspace_id,created_at);
CREATE TRIGGER analysis_daily_capacity BEFORE INSERT ON analysis_runs
WHEN NOT EXISTS(SELECT 1 FROM analysis_runs WHERE workspace_id=NEW.workspace_id AND actor=NEW.actor AND request_key=NEW.request_key)
AND ((SELECT count(*) FROM analysis_runs WHERE actor=NEW.actor AND created_at>NEW.created_at-86400)>=10
 OR (SELECT count(*) FROM analysis_runs r WHERE r.actor=NEW.actor AND r.cancelled_at IS NULL AND r.expires_at>NEW.created_at
 AND EXISTS(SELECT 1 FROM analysis_items i LEFT JOIN jobs j ON j.id=i.job_id WHERE i.run_id=r.id AND (i.state IN ('pending','resolving') OR (i.state='dispatched' AND j.status IN ('queued','running')))))>=3)
BEGIN SELECT RAISE(ABORT,'analysis_capacity'); END;
-- Removing a member removes their run metadata; existing job authorization remains mandatory.
CREATE TRIGGER analysis_member_removed AFTER DELETE ON members BEGIN
 DELETE FROM analysis_runs WHERE workspace_id=OLD.workspace_id AND actor=OLD.user_id;
END;
