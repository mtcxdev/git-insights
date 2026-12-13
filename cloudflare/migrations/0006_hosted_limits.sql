-- Bound persistent account/workspace objects without introducing billing tiers.
CREATE TRIGGER workspace_owner_capacity BEFORE INSERT ON members
WHEN NEW.role='owner' AND (SELECT count(*) FROM members WHERE user_id=NEW.user_id AND role='owner')>=20
BEGIN SELECT RAISE(ABORT,'object_capacity'); END;
CREATE TRIGGER repository_capacity BEFORE INSERT ON repositories
WHEN NOT EXISTS(SELECT 1 FROM repositories WHERE workspace_id=NEW.workspace_id AND repository_id=NEW.repository_id)
AND (SELECT count(*) FROM repositories WHERE workspace_id=NEW.workspace_id)>=100
BEGIN SELECT RAISE(ABORT,'object_capacity'); END;
CREATE TRIGGER schedule_capacity BEFORE INSERT ON schedules
WHEN NEW.enabled=1 AND NOT EXISTS(SELECT 1 FROM schedules WHERE workspace_id=NEW.workspace_id AND repository_id=NEW.repository_id AND actor=NEW.actor AND options=NEW.options AND enabled=1)
AND (SELECT count(*) FROM schedules WHERE workspace_id=NEW.workspace_id AND enabled=1)>=50
BEGIN SELECT RAISE(ABORT,'object_capacity'); END;
