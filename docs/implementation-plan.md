# Git Insights implementation plan

Status: approved direction; implementation in checkpoints on foundation. The earlier CLI foundation is provisional. This plan supersedes the original CLI-only scope.

## Product and license

Git Insights is an MIT-licensed repository intelligence platform for public and authorized private GitHub repositories and local Git repositories. All features are available without commercial license restrictions. The official hosted service and independently self-hosted installation use the same open-source code. Donations via GitHub Sponsors are voluntary, confer no special software rights, and are never required to use the product. No billing, license server, paid features, or mandatory donation prompts. Hosted resource limits protect availability, not monetization. Retain existing MIT notice. Do not modify other repositories in this project.

## Operating modes

- Offline CLI: inspect existing Git history with no account or network. Optional local HTML report.
- Remote CLI: authenticate to a configured Git Insights instance; submit authorized repository scans, inspect progress and download reports.
- Web: sign in with GitHub, select repositories via GitHub App installation, inspect results, schedule rescans and export.
- Self-hosting: documented Docker Compose deployment with own GitHub App, secrets and persistent storage; cloud deployment separately documented.

Local analysis and remote results share a versioned report schema; GitHub-only fields are explicitly unavailable locally, never represented as zero.

## Architecture and boundaries

Python 3.10+ analytics and CLI (standard-library runtime for offline mode); separate optional server/runner dependencies. React/TypeScript dashboard. Cloudflare Workers control plane, D1 metadata and job state, R2 report storage, Queues dispatch, scheduled Workers for periodic scans. Isolated native Git Linux runner (Cloudflare Containers if viable, or separately deployable runner). Evaluate resource limits/costs before choosing runner; Workers cannot run native Git directly. Portable Docker Compose control plane/runner with storage and dispatch adapters, not dependent on Cloudflare credentials. Define shared API contract and schema before implementing both deployment adapters. No cross-product account integration in v1.

Remote scans accept repository IDs from verified GitHub API, not arbitrary clone URLs. Public unauthenticated repository lookup may be supported with strict github.com allowlist and rate limits. Private repositories always require installation and current user access; installation membership alone is not sufficient authorization. Resolve exact commit SHA before scanning; no code checkout or execution. Use bare temporary clones, disable hooks, external diffs/textconv, submodules, lazy fetch and interactive prompts. Use bounded clone size, disk, CPU, memory, process timeout and concurrency; fail explicitly when limits reached. Do not store source objects or access tokens in reports, logs or permanent storage. Delete clones on success/failure and sweep abandoned jobs. Derived private analytics are sensitive.

## GitHub authorization

GitHub App with mandatory metadata and contents read permissions; optionally pull requests, issues and actions read permissions for corresponding analytics; no write permissions. Authenticate the user separately from installing the app, using state-bound authorization flows and secure sessions. Verify access to selected repositories and organization permissions on every relevant operation; never rely on client-supplied owner/installation IDs. Installation JWT/private key stays server-side; issue short-lived repo-scoped tokens, no secrets in argv or logs. Validate webhook HMAC over raw bytes, deduplicate delivery IDs, handle installation suspended/deleted and repository removal, immediately revoke access and cancel jobs. GitHub rate limit handling with bounded retries and backoff. User can disconnect and delete derived analytics.

## Analytics contracts

- Overview: commits, contributor count, dates, branches, tags, tracked files, repo metadata when available.
- Contributors: identity normalization, activity, contribution distribution and explicitly defined ownership proxies.
- Activity: UTC date filters, ISO weeks, month, weekday and hour; no fake zero-filled data unless requested.
- Churn: path/directory additions and deletions, binary changes, rename/merge policy documented.
- Hotspots: transparent frequency/churn metrics, no unsupported claims of developer performance.
- Branches/releases: reachability, divergence, merged/stale criteria, tag intervals.
- Compare: revisions, release ranges, repositories and periods with consistent definitions.
- Remote only: PR throughput/reviews, issues/backlog, CI outcomes/duration and repository metadata where permission granted.
- Reports: terminal, JSON, CSV, Markdown, standalone HTML; escape untrusted text in HTML/terminal, formula injection-safe CSV. Private exports require authorization and never public by default.

## Delivery checkpoints and exit criteria

| CP | Deliverable | Exit criteria |
|---|---|---|
| 01 | Architecture and foundation | Plan committed, existing CI failures addressed, package boundaries and README reflect approved modes, MIT unchanged |
| 02 | Shared Git data engine | Revision resolution, ref enumeration, batched parsing, bounded subprocess handling; tests for empty, shallow, bare and worktree repos |
| 03 | Offline CLI | Core commands, filters, deterministic output, error handling, terminal and JSON compatibility |
| 04 | GitHub read API adapter | Pagination, rate limits, allowlisted endpoints, typed normalization, mocked HTTP tests |
| 05 | GitHub App and identity | OAuth/state, installation discovery, scoped token issuance, access revalidation, signed webhook handling |
| 06 | Isolated remote scanner | Bare clone, immutable revision, quotas, cancellation, cleanup, no source retention; fixture tests |
| 07 | Control plane | Workspaces, membership, repository selection, scan job lifecycle, persistence and tenant isolation |
| 08 | Core analytics parity | Local and remote fixture reports match where semantics overlap |
| 09 | Advanced analytics | Branches, releases, hotspots, comparison, PR/issues/CI metrics with availability flags |
| 10 | Dashboard foundation | Accessible responsive navigation, workspace selection, empty/error/loading states |
| 11 | Dashboards and exports | Charts, filters, report exports, private data access checks |
| 12 | Incremental and scheduled scans | Deduplication, retry/cancellation, webhook-driven scans, rate limits, stale/revoked access handling |
| 13 | API and remote CLI | Documented authenticated API, remote job/status/report commands, contract tests |
| 14 | Deployment | Cloudflare control plane and verified runner; Docker Compose with own GitHub App; setup prompts and env placeholders |
| 15 | Performance and resilience | Large repository benchmarks, bounded queues and scan quotas, retention, backpressure |
| 16 | Hosted operations | Abuse prevention, operational quotas, donation link, privacy/data deletion and observability; no licensing or billing gates |
| 17 | Functional verification | Unit/integration tests, real Git fixtures, mock GitHub and optional live integration with test app; Linux/Windows/macOS CLI, Linux server/runner |
| 18 | Release preparation | Installation guides, architecture, GitHub App setup, deployment, security reporting, changelog and reproducible release packaging |

## CI and review

Keep CI lightweight, no persistent build artifacts unless needed for releases. Test CLI on supported Python versions and Linux, Windows, macOS; server/runner on Linux. Use fake credentials and local fixtures in untrusted PR runs, no private repository access or deployment secrets. Every checkpoint must state commit, tests observed and limitations. Preserve main until review/merge decision. Do not call a checkpoint complete when required checks fail or remain unverified.

## Post-implementation portfolio audit

After Git Insights and the independently developed StatusKit are complete, conduct a separate baseline security and compatibility audit across retained projects. The implementation still includes secure defaults and routine tests from the start. Audit scope includes permissions, secrets, dependencies, supply chain, data isolation, resource limits, platform/runtime compatibility, installation, deployment and documentation. No changes to unrelated repos as part of Git Insights.
