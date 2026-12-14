
-- Separate, bounded narrative lifecycle. Evidence stays immutable in private R2.
CREATE TABLE interpretations (
 job_id TEXT PRIMARY KEY REFERENCES reports(job_id) ON DELETE CASCADE,
 actor INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 evidence_hash TEXT NOT NULL, model TEXT NOT NULL, prompt_version INTEGER NOT NULL,
 private_consent INTEGER NOT NULL DEFAULT 0 CHECK(private_consent IN (0,1)),
 state TEXT NOT NULL CHECK(state IN ('queued','running','ready','failed')),
 attempts INTEGER NOT NULL DEFAULT 0, next_at INTEGER NOT NULL,
 lease TEXT, lease_until INTEGER, narrative TEXT CHECK(narrative IS NULL OR length(narrative)<=16000),
 error_code TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE INDEX interpretations_due ON interpretations(state,next_at,lease_until);
CREATE TABLE ai_budget (day INTEGER PRIMARY KEY,calls INTEGER NOT NULL CHECK(calls BETWEEN 1 AND 20));
CREATE TRIGGER interpretations_member_removed AFTER DELETE ON members BEGIN
 DELETE FROM interpretations WHERE actor=OLD.user_id AND job_id IN (SELECT id FROM jobs WHERE workspace_id=OLD.workspace_id);
END;
