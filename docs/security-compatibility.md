# Checkpoint 17 — Security and compatibility review

Scope: source review and existing CI matrix for Git Insights. This is not a penetration test or production sign-off.

Fixed in this pass:
- Numeric GitHub pagination previously accepted any repository ID with the same endpoint suffix. It now resolves and checks the expected repository identity before following a numeric next link; a regression fixture rejects unrelated IDs.
- Native broker credential comparisons now use WebCrypto HMAC verification rather than ordinary string equality.
- Native GitHub discovery reuses installation/repository results within a single request, avoiding repeated list calls for every connected repository. Grant issuance clears the relevant cache first. No persistent authorization cache is introduced.
- Dashboard Escape closes the mobile menu, the skip link no longer changes application sections, and displayed CLI credentials clear on navigation/workspace changes. Privacy settings remain accessible when workspace data is unavailable.

Verification: existing CI covers Python 3.10/3.12/3.14, Linux/Windows/macOS, frontend type/build tests, local SQLite/native Worker fixtures and Docker startup smoke. A separate workflow now audits installed Python and npm dependencies and runs a real Chromium smoke test on production-built assets at desktop/mobile widths with mocked authenticated API responses, including workspace switching, theme, deletion confirmation, and sign-out. The browser test checks layout overflow and basic keyboard behavior; it is not a full WCAG audit. Results must be checked before release.

Remaining release blockers: scanner subprocess isolation is not a security sandbox, and the long-lived runner shares an OS identity with its children. Do not host private repositories from unrelated tenants before disposable job-level isolation, credential separation and egress restrictions are verified. Live GitHub OAuth/installation tokens, Cloudflare D1/R2/Queues behavior, Access-protected runner and real end-to-end scans remain untested. Account deletion races, authorization generation/tombstones, webhook replay retention, request rate limits at unauthenticated ingress, full API parity and browser accessibility need further review. Dependency lockfiles, pinned base image digests and supply-chain review remain open. Dependency audit jobs are not equivalent to a clean vulnerability report until successful results have been inspected.

Do not merge or tag a production-ready release on the basis of mocked integration tests alone.
