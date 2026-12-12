-- Native job dispatch and private report lifecycle.
ALTER TABLE jobs ADD COLUMN dispatch_ready INTEGER NOT NULL DEFAULT 0;
CREATE INDEX jobs_dispatch ON jobs(status,dispatch_ready,not_before,created_at);
CREATE UNIQUE INDEX jobs_active_dedup ON jobs(workspace_id,repository_id,requested_by,revision,options)
 WHERE status IN ('queued','running');
CREATE TABLE report_gc (object_key TEXT PRIMARY KEY, queued_at INTEGER NOT NULL);
CREATE TRIGGER reports_gc AFTER DELETE ON reports BEGIN
 INSERT OR IGNORE INTO report_gc(object_key,queued_at) VALUES(OLD.object_key,unixepoch());
END;
CREATE TABLE maintenance (name TEXT PRIMARY KEY,value TEXT NOT NULL);
