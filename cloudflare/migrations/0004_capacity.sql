-- Uniform operational limits. Triggers apply to manual and scheduled jobs.
CREATE INDEX jobs_active_workspace ON jobs(workspace_id,status);
CREATE INDEX jobs_active_repository ON jobs(workspace_id,repository_id,status);
CREATE INDEX jobs_active_actor ON jobs(requested_by,status);
CREATE INDEX jobs_retention ON jobs(status,updated_at);
CREATE TRIGGER jobs_queue_capacity BEFORE INSERT ON jobs
WHEN NEW.status IN ('queued','running') AND NOT EXISTS (
 SELECT 1 FROM jobs j WHERE j.workspace_id=NEW.workspace_id AND j.repository_id=NEW.repository_id
 AND j.requested_by=NEW.requested_by AND j.revision=NEW.revision AND j.options=NEW.options AND j.status IN ('queued','running')
) AND (
 (SELECT count(*) FROM jobs WHERE workspace_id=NEW.workspace_id AND status IN ('queued','running'))>=50
 OR (SELECT count(*) FROM jobs WHERE requested_by=NEW.requested_by AND status IN ('queued','running'))>=30
 OR (SELECT count(*) FROM jobs WHERE status IN ('queued','running'))>=1000
)
BEGIN SELECT RAISE(ABORT,'queue_capacity'); END;
