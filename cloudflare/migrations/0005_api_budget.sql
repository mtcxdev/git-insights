-- Fixed-window authenticated API request budgets; no client IP or token stored.
CREATE TABLE api_budget (actor INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, bucket INTEGER NOT NULL, requests INTEGER NOT NULL, PRIMARY KEY(actor,bucket));
CREATE INDEX api_budget_expiry ON api_budget(bucket);
