# HTTP API and remote CLI

Portable WSGI Application provides the following same-origin endpoints. Serve behind a trusted HTTPS reverse proxy with bounded requests, timeouts, rate limits and sanitized logs; this is not a deployed service yet.

- GET /auth/login and /auth/callback: GitHub App OAuth; secure HttpOnly SameSite=Lax session cookie and browser-bound state.
- GET /api/v1/dashboard: identity and workspaces.
- POST /api/v1/workspaces: {name}.
- GET /api/v1/installations and /api/v1/installations/{id}/repositories: repository discovery.
- GET /api/v1/workspaces/{id}/dashboard: authorized repository and job lists (latest 100 jobs).
- POST /api/v1/workspaces/{id}/repositories: {installation_id,repository_id}.
- POST /api/v1/workspaces/{id}/jobs: {repository_id,revision?,options?}; defaults to verified default-branch SHA.
- GET /api/v1/workspaces/{id}/jobs/{job}: status.
- GET .../report and .../export?format=json|csv|markdown|html: authorized report/attachment.
- POST .../cancel: cancellation.
- POST /api/v1/cli-token: browser-only, one token per session; POST /api/v1/logout: revoke current session or CLI token.
- POST /webhooks/github: raw signature verification and scheduler invalidation.

Cookie-authenticated mutations require a matching configured Origin; bearer tokens do not use cookies. Every private report/export checks tenant membership and GitHub access. Responses are no-store and errors are sanitized. CLI credentials are random, stored hashed, bound to a live session and rotated by generating a new token in settings. Set GIT_INSIGHTS_SERVER to your HTTPS origin and GIT_INSIGHTS_TOKEN securely in the environment; do not pass secrets in command arguments or commit them. Examples: git-insights remote account; git-insights remote installations; git-insights remote workspace-create Team; git-insights remote discover 123; git-insights remote connect WORKSPACE 123 456; git-insights remote scan WORKSPACE 456 --command activity; git-insights remote status WORKSPACE JOB; git-insights remote report WORKSPACE JOB --format html; git-insights remote cancel WORKSPACE JOB.

Dispatcher claims a leased job, obtains current actor authorization and scoped installation token, calls the scanner, then rechecks access before publishing. It requires a deployment-provided user-token resolver and hard runner isolation. Session refresh is serialized within a single API process only; multi-process deployment must supply a shared lock. The browser currently supports sign-in and CLI token creation, report browsing and export; repository creation/connection and scan mutation UI remain to be wired. Scheduled scan API management, paging beyond first 100 jobs, production serving/configuration, Cloudflare adapters and live integration remain pending. Tests exercise the portable WSGI callable and mocked GitHub/scan operations.

## Comprehensive analysis runs (native Workers API)

All endpoints are relative to /api/v1/workspaces/{workspace_id}. Browser requests use the existing session and same-origin mutation checks. Runs are private to their creator, with current membership and per-repository authorization required on detail reads. The legacy jobs API remains available.

- POST /analyses: {mode:"single"|"selected"|"all", repository_ids:[8,9], request_key:"32 lowercase hex characters"}. Omit repository_ids for all; single requires exactly one. All means all connected workspace repositories at admission (maximum 100), not every repository in the GitHub account. Explicitly connect additional authorized repositories first. Returns 202 {id}. Idempotent for the same normalized request; a conflicting use of the same key returns 409.
- GET /analyses: recent creator-owned runs, with aggregate lifecycle counts only.
- GET /analyses/{id}: per-child status, pinned revision, authorized repository metadata and job ID. Revoked or unavailable items expose only position and unavailable status. Existing jobs/{id}/report and export APIs provide child evidence.
- POST /analyses/{id}/cancel: cancels pending children and only jobs owned by the run; existing completed reports survive.
- POST /analyses/{id}/retry: {request_key:"32 lowercase hex characters"}. Creates a new run for failed/cancelled children that remain accessible, resolving fresh revisions.

Pending work expires after 24 hours; run records expire after 30 days. Admission limits are 10 runs per actor per rolling day and 3 active runs; each has at most 100 children. Existing job capacity, cancellation and authorization constraints remain in force. The jobs Worker maintenance cron admits up to 3 children per invocation. Revisions are resolved and pinned at each child's first successful authorized dispatch, not at initial selection. A queue-capacity or duplicate-active-job delay preserves the pinned SHA. This is not an atomic same-time snapshot of multiple repositories. Batch API is native-only for now; portable single-scan API remains unchanged.
