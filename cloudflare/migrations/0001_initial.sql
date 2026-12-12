-- Proposed native D1 schema. Not used by the transitional edge gateway.
CREATE TABLE users (id INTEGER PRIMARY KEY,login TEXT NOT NULL);
CREATE TABLE workspaces (id TEXT PRIMARY KEY,name TEXT NOT NULL,created_at INTEGER NOT NULL);
CREATE TABLE members (workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,user_id INTEGER NOT NULL REFERENCES users(id),role TEXT NOT NULL CHECK(role IN ('owner','member','viewer')),PRIMARY KEY(workspace_id,user_id));
CREATE TABLE repositories (workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,repository_id INTEGER NOT NULL,installation_id INTEGER NOT NULL,full_name TEXT NOT NULL,private INTEGER NOT NULL CHECK(private IN (0,1)),PRIMARY KEY(workspace_id,repository_id));
CREATE TABLE jobs (id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL,repository_id INTEGER NOT NULL,requested_by INTEGER NOT NULL REFERENCES users(id),revision TEXT NOT NULL,options TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','cancelled')),attempts INTEGER NOT NULL DEFAULT 0,not_before INTEGER NOT NULL DEFAULT 0,lease_hash TEXT,lease_until INTEGER,created_at INTEGER NOT NULL,updated_at INTEGER NOT NULL,error_code TEXT,FOREIGN KEY(workspace_id,repository_id) REFERENCES repositories(workspace_id,repository_id) ON DELETE CASCADE);
CREATE INDEX jobs_due ON jobs(status,not_before,created_at);
CREATE INDEX jobs_scope ON jobs(workspace_id,repository_id,created_at);
CREATE TABLE reports (job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,object_key TEXT NOT NULL UNIQUE,sha256 TEXT NOT NULL,byte_length INTEGER NOT NULL,created_at INTEGER NOT NULL);
CREATE TABLE deliveries (id TEXT PRIMARY KEY,digest TEXT NOT NULL UNIQUE,created_at INTEGER NOT NULL);
CREATE TABLE schedules (id TEXT PRIMARY KEY,workspace_id TEXT NOT NULL,repository_id INTEGER NOT NULL,actor INTEGER NOT NULL REFERENCES users(id),options TEXT NOT NULL,interval_seconds INTEGER NOT NULL,push_enabled INTEGER NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,next_at INTEGER NOT NULL,claim_hash TEXT,claim_until INTEGER,last_revision TEXT,FOREIGN KEY(workspace_id,repository_id) REFERENCES repositories(workspace_id,repository_id) ON DELETE CASCADE);
CREATE INDEX schedules_due ON schedules(enabled,next_at);
CREATE TABLE sessions (session_hash TEXT PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),ciphertext TEXT NOT NULL,expires_at INTEGER NOT NULL);
CREATE TABLE oauth_attempts (state_hash TEXT PRIMARY KEY,browser_hash TEXT NOT NULL,ciphertext TEXT NOT NULL,expires_at INTEGER NOT NULL);
CREATE TABLE cli_tokens (token_hash TEXT PRIMARY KEY,session_hash TEXT NOT NULL REFERENCES sessions(session_hash) ON DELETE CASCADE,expires_at INTEGER NOT NULL);
