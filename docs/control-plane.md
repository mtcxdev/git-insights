# Portable control plane

Checkpoint 7 implements a SQLite reference data layer and encrypted session storage. It is a library, not yet an HTTP server or Cloudflare deployment. This establishes the transaction and authorization contracts that the later D1/R2/Queues adapter must match. SQLite reports are stored in the same database for atomic completion; deployment can move them to object storage with a transactional publication protocol.

## Model

GitHub numeric users own workspaces; workspace owners manage member and viewer roles. Connected repositories use numeric repository and installation IDs. Repository selection, metadata listing, job creation, job status and reports require local membership plus a fresh GitHub authorization callback bound to the actor. Membership alone never authorizes private repository data. Viewer roles cannot create or cancel jobs. Owners may disconnect and delete repository-derived data, including associated jobs and reports. Local membership changes invalidate queued and running jobs. Verified installation invalidation removes associated data. API errors fail closed.

Scan jobs carry an immutable commit SHA and validated report options, not access tokens. Trusted dispatchers claim jobs atomically using expiring opaque leases, whose hashes alone are persisted. Completion is transactional, requires a live lease, validates report scope and limits payload size. Cancellation or removal invalidates leases. Expired running jobs become terminal failures when the dispatcher next claims; retries and scheduling are deferred. A trusted dispatcher must revalidate the original actor's current GitHub access and issue a short-lived scan token before each scan; the storage layer does not perform network dispatch itself.

## Sessions

The optional server crypto extra provides Fernet authenticated encryption for GitHub access/refresh tokens and OAuth state/verifiers. Session and state IDs are stored as hashes. OAuth state consumption is atomic, browser-bound and expiring. Session credentials can be rotated with compare-and-swap, revoked per session or per user and pruned on expiry. A deployment must supply a dedicated secret encryption key (distinct from GitHub secrets), protect database and backups, and serialize remote refresh calls per session. The HTTP layer must use secure HttpOnly SameSite cookies, rotate session IDs after login, apply CSRF protection, rate limits and enforce server-derived actor identity. Session helpers do not create browser routes.

## Remaining work

Cloudflare D1 schema/migrations, R2 report storage, HTTP routes, durable webhook deduplication and transactional event handling, network dispatcher wiring, lease renewal, concurrency quotas and live integration are not implemented here. The schema is an initial reference; no production migration history yet. SQLite deletion removes logical rows; production retention, physical erasure and backup policies need explicit deployment treatment. No external repositories are accessed by tests. Authorization callbacks are mocked; this is not proof of live tenant isolation across deployed services.
