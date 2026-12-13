-- A refresh is single-flight. Abandoned or ambiguous refreshes require re-login.
ALTER TABLE sessions ADD COLUMN refresh_lock TEXT;
ALTER TABLE sessions ADD COLUMN refresh_started INTEGER;
CREATE INDEX sessions_actor ON sessions(user_id,expires_at);
CREATE UNIQUE INDEX schedules_policy ON schedules(workspace_id,repository_id,actor,options) WHERE enabled=1;
