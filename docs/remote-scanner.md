# Remote scan runner

Checkpoint 6 adds a Linux-only process-supervised Git snapshot runner. It is not yet a deployed service or a complete security sandbox.

The control plane must first authorize a user and installation using the GitHub App, obtain a repository-scoped token, and resolve an immutable full commit SHA from GitHub. The runner accepts only the verified repository identity, matching token and exact SHA. It rechecks repository identity via GitHub API before fetching. The current runner handles one commit history snapshot (overview, contributors, activity and churn); all-ref and ref-inventory scans are deliberately rejected until a multi-ref snapshot contract exists.

The worker creates a bare repository with no templates, fetches the requested SHA into a private scan ref over HTTPS, disables redirects, credential helpers, hooks and submodule recursion, and never checks out or runs repository files. Only github.com is used for Git fetch. Tokens travel in a bounded stdin pipe to the worker and transient Git process environment, not in URLs, arguments, persistent config or report data. The child starts with a minimal environment, and local analysis disables global/system Git config. The runner removes its temporary directory on normal completion, error or cancellation. Host termination or crashes can leave orphaned directories; deployment must provide disposable volumes and a sweeper.

## Resource defaults

- Wall time: 300 seconds per scan.
- CPU: 120 seconds per process.
- Address space: 512 MiB per process.
- Scratch disk: 512 MiB, monitored at 50 ms intervals; GitHub repository size is an admission estimate, not a hard size guarantee.
- Report: 16 MiB.
- Request: 64 KiB.

The supervisor kills the worker process group on cancellation, limit violation or failure. Child stderr is discarded to avoid secrets and private paths leaking. These are best-effort process limits, not aggregate cgroup limits or hard disk quotas. The production deployment MUST run one scan per isolated, unprivileged container with aggregate memory/CPU/pid limits, a hard scratch quota, read-only root filesystem, no cloud credentials, restricted network egress and automatic cleanup. No co-tenant access to process environment, volumes or reports. Do not expose this module directly to untrusted clients.

The control plane owns persistent jobs, authorization rechecks, dispatch concurrency, cancellation signals, retries and report retention. Remote public repositories without a GitHub App installation are not yet supported. No real GitHub clone or live private repository was used in tests. Tests exercise local Git fixtures, mocked fetch/API transport and actual Linux supervisor child processes; container-level isolation is deferred to deployment verification.
