# Native deployment completion guide

The native Workers now include session refresh and scheduled execution. Refresh is guarded by a D1 single-flight lock and conditional publication. An ambiguous or abandoned rotating-token exchange revokes the affected session rather than retrying a possibly consumed credential. Sessions last at most 30 days and never beyond the refresh expiry. Scheduled scans require a valid session belonging to the original actor, fresh GitHub authorization and current default-branch resolution. They reuse successful immutable snapshots, except engineering reports; failed or cancelled scans are not reused. Authorization loss disables a policy. The cron currently ticks at 15-minute intervals, five policies per invocation; scale and latency limits must be reviewed before hosting.

## Configure

Run python scripts/setup-cloudflare.py from the repository. It creates ignored local Wrangler configs using existing resource names and a D1 UUID. No real provisioning or deployment is performed by the script. Authenticate Wrangler and select your intended account. Create D1, a private R2 bucket and both queues first. Use the names selected during setup. Build web assets with npm install and npm run build in web/. Pin dependency versions and review deployment requirements before production.

Set secrets on the auth Worker: SESSION_KEY, GITHUB_CLIENT_SECRET, GITHUB_WEBHOOK_SECRET, GITHUB_PRIVATE_KEY (PKCS#8), AUTH_BROKER_SECRET. Set AUTH_BROKER_SECRET (same value), RUNNER_SECRET and SERVICE_SECRET (distinct) on the jobs Worker. Use Wrangler secret put with the corresponding local config. Keep secrets out of source and shell history. Configure GitHub OAuth callback and webhook as documented in native-auth.md.

Apply all D1 migrations using wrangler d1 migrations apply DB --remote --config cloudflare/wrangler.auth.local.jsonc. Verify the account and database before running. Deploy the auth Worker first (with its public custom domain), then the jobs Worker with its service binding. Configure a Cloudflare Access service-auth policy on the jobs domain BEFORE publishing it; issue a service token dedicated to the runner. Verify unauthenticated access fails closed. No live Cloudflare deployment has been attempted here.

## Linux runner

Copy .env.native.example to an ignored .env.native and set the protected HTTPS origin, runner secret and Cloudflare Access service token. Run docker compose --env-file .env.native -f compose.native.yaml up -d --build. The runner uses TLS, rejects redirects and never accepts arbitrary URLs from jobs. It remains a long-lived container, not per-job isolation; hosted multi-tenant execution requires a disposable sandbox and network egress controls. Do not expose the runner daemon credential or Access token to scan subprocesses. The existing scanner sanitizes subprocess environment but this is not a hardened OS sandbox.

## UI and API

Workspace creation, GitHub installation/repository connection, scan submission and cancellation forms are wired to both adapters. Native schedule endpoints: GET/POST /api/v1/workspaces/{id}/schedules, POST /api/v1/workspaces/{id}/schedules/{schedule}/disable. POST body: repository_id, interval_seconds (900–2592000), on_push, options. Scheduled policies are native-only for now; browser schedule forms, member management, connection deletion controls and live browser inspection remain outstanding.

CI tests mock GitHub and Cloudflare bindings. Real D1/R2/Queues semantics, actual OAuth, Access-protected runner callbacks, resource quotas and a complete remote scan still need staging verification. The deployment checkpoint remains partial until live verification and per-job runner isolation are completed.

For a managed Docker service instead of a Linux VPS, see [Render scanner setup](render-deployment.md). The free-tier profile is for restricted testing and uses smaller scan budgets.

## Hosted Pages pilot

The canonical git-insights.pages.dev deployment can use the Pages Functions gateway with a production service binding GI_AUTH to the private auth Worker. The preview build stays synthetic until GitHub configuration is complete. `npm run build:pages:live` is the separate authenticated build. The hosted deployment sets GI_ALLOWED_GITHUB_ACTOR to the operator's numeric GitHub account ID and fails closed until GitHub secrets are configured. The temporary registration helper was retired after the owner registered the GitHub App. Register a dedicated private, read-only app using GitHub developer settings for any new self-hosted instance. Do not publish private keys or the one-time conversion code. Install the app on selected trusted repositories only. Public multi-tenant access remains blocked pending isolated runner verification.

For self-hosted dashboards, set the public build variable `VITE_GITHUB_APP_SLUG` to your own GitHub App slug to display its installation link. The canonical hosted dashboard defaults to `git-insights-mtcx`. After installation, refresh installations in the repository connection form.
