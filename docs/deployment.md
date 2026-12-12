# Deployment

## Portable self-hosting (initial implementation)

Requirements: Linux host with Docker Engine and Compose, a public HTTPS origin, GitHub App and adequate disk/RAM. Build and run from repository root:

1. Register your own GitHub App following github-app.md. Set callback to PUBLIC_ORIGIN/auth/callback and webhook to PUBLIC_ORIGIN/webhooks/github. Enable expiring user tokens and repository read permissions. Generate the private key and webhook/client secrets.
2. Run python scripts/setup.py. It prompts for required settings, generates independent session and runner secrets and writes .env without replacing an existing file. .env.example contains placeholders. The PEM must be readable by container UID 10001; use an appropriately restricted file or ACL. Do not commit the key or environment.
3. Configure an HTTPS reverse proxy to 127.0.0.1:8080. Block /internal and /internal/* at the proxy, disable request/response body and OAuth query logging, set request/connection limits. Do not expose port 8080 directly. Use a fixed external origin matching GI_ORIGIN.
4. docker compose up -d --build. Health check: /health. The API serves built dashboard assets and routes; the separate runner polls for authenticated leases. No GitHub App private key, database or user refresh tokens in runner. The shared runner credential is privileged, must remain private, and is sent only over the trusted Compose control network. Use TLS/mTLS if services cross hosts.
5. Back up the data volume and session encryption key securely. Do not use docker compose down -v unless intentionally destroying data.

The scanner container is unprivileged, read-only with bounded tmpfs, memory, CPU and process count. It processes one job at a time, removes scratch data, and polls for lease cancellation. It is a long-lived single-slot runner, NOT a disposable container per scan; enforce dedicated single-tenant deployment and network egress allowlisting outside Compose. The default Compose egress network is not an allowlist. Production hosted isolation needs a per-job execution environment, hard quota verification, orphan cleanup and credential separation from the runner daemon. Scheduler grants depend on an unexpired browser session, so schedules stop when the actor session expires; durable explicit consent/grants are future work. Single API process owns refresh locking. No multi-replica deployment yet.

## Transitional Cloudflare gateway

cloudflare/edge.mjs and wrangler.jsonc are an optional static asset + HTTPS API proxy, not a native control plane. Build web assets first. Configure PUBLIC_ORIGIN and API_ORIGIN, create a Cloudflare Access service-auth policy for the separately deployed API origin and put ORIGIN_ACCESS_ID and ORIGIN_ACCESS_SECRET in Worker secrets. Add your own custom domain and use Wrangler to deploy only after reviewing configuration. Do not publish the origin directly. Ensure internal routes are blocked at both gateways. OAuth callback and Origin validation use PUBLIC_ORIGIN; Access service auth must allow the proxy through without interactive redirects.

The proposed D1 migration is under cloudflare/migrations. It is intentionally not bound to the transitional gateway. Native D1 identity, encrypted session and tenant checks, R2 publication/retention, queue dispatch and scheduled Worker adapters are not implemented or deployed. Native execution still requires an isolated Linux runner. Do not apply this schema to an existing database or advertise the gateway as the native deployment. This checkpoint is partial until the native adapters and live runner tests are complete.

CI deployment smoke uses synthetic values, no live GitHub App. Builds are not reproducible until dependency lockfiles and image digests are pinned. No public deployment performed.
