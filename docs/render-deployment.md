# Render scanner (restricted testing)

Render can host the Git scanner without a dedicated Linux server. The dashboard, authentication, queue, job state and reports remain on Cloudflare. This is a single-slot experimental deployment for the operator's own trusted repositories, not a public multi-tenant scanning service.

## Create the service

In Render, create a Blueprint from this repository (main), or a Docker Web Service using Dockerfile.render. The Blueprint render.yaml selects the Free compute plan, a public health check at /health, and four unsupplied environment variables. Review the plan before deploying. Do not run a separate cron worker on Render just to keep this alive.

Set the following in Render's secret environment settings after the Cloudflare Jobs Worker and Access service policy are ready:

- GI_NATIVE_ORIGIN: https://git-insights-runner.mtcx.store (the planned private-to-authorized-clients ingress; not a Render URL)
- GI_RUNNER_SECRET: same secret as the Jobs Worker
- GI_ACCESS_CLIENT_ID and GI_ACCESS_CLIENT_SECRET: dedicated Cloudflare Access service credentials

The health server listens on 0.0.0.0:$PORT (default 10000). GET/HEAD /health exposes only a constant response. There is no inbound scan API. The poller makes outbound authenticated HTTPS requests to claim one job every 30 seconds while idle; the health route does not trigger or authorize scans. No repository data or tokens are logged.

## Free compute limits

The Render profile uses 192 MiB virtual address space per scan subprocess, a monitored 128 MiB scratch budget, 2 MiB report limit, 180 seconds wall time and 90 seconds CPU per process. Git fetch uses one pack thread and smaller pack caches. Scratch is on the ephemeral filesystem, not a RAM-backed tmpfs. Full exact-SHA history is retained; oversized scans fail instead of silently returning shallow or truncated analytics.

These are conservative starting limits and not a hard aggregate 512 MB memory guarantee. Git, the parent process, native libraries, filesystem caches and Python report serialization consume additional resources. Inspect Render memory metrics and test representative small repositories first. OOM/restarts can interrupt leases; the control plane expires stale jobs. The Free service can sleep after 15 minutes without incoming traffic and can be suspended for unusually high service-initiated traffic. Free instance hours are shared across the workspace. Prefer the paid service or a compliant on-demand design if uptime or traffic becomes a problem. See https://render.com/docs/free.

## Security

Do not expose this deployment to unrelated users' private repositories. The runner is a non-root single-slot service but has no independent per-job container boundary, hard aggregate scratch quota or verified egress restrictions. GitHub App authorization, the protected Jobs Worker and its service token must be configured and verified before enabling live scans. Do not grant broad repository access, expose secrets to the browser, or disable Access. Do not use production credentials in tests. The standard native Docker runner remains available with its original default limits.

## Local smoke check

Build with docker build -f Dockerfile.render -t git-insights-render . and run using the configured secret environment and port 10000. The health check confirms process HTTP liveness, not GitHub or queue readiness. Verify an actual authorized test scan before treating the service as operational.
