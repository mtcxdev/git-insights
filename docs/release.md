# Release preparation and operator handoff

Candidate version: 0.1.0 (unreleased). The offline CLI and experimental remote components are maintained in one package; the local command requires no optional server dependencies.

## Package verification

Run `python -m pip install build twine`, then `python -m build` and `python -m twine check dist/*`. Install the wheel in a clean virtual environment and run the CLI against a disposable Git repository. The package-check workflow repeats the build with a fixed SOURCE_DATE_EPOCH, compares wheel and sdist SHA-256 digests, installs the wheel without runtime dependencies, and verifies metadata and reports. No publishing credentials or deployment secrets are used. Build tools are resolved at CI time, so repeatability within a run is not a guarantee of cross-environment reproducibility.

## Release gates

| Item | State |
| --- | --- |
| MIT license and optional sponsorship | Retained |
| Installation, architecture, API and deployment guides | Written |
| Changelog and security reporting | Written |
| Cross-platform CLI/core CI | Passed on previous checkpoint |
| Security/browser workflows | Re-run required after fixture corrections |
| Wheel/sdist integrity and repeat-build checks | Awaiting package CI |
| npm lockfile and fully pinned build inputs | Outstanding |
| Live GitHub App OAuth/scoped token and end-to-end scan | Outstanding |
| Live Cloudflare D1/R2/Queues/Access integration | Outstanding |
| Disposable per-job sandbox and egress restriction | Outstanding |
| Full dashboard accessibility and adapter parity | Outstanding |

No tag, GitHub release, PyPI publication, main merge or infrastructure deployment is performed by this workflow. Keep foundation as the development branch until review and an explicit merge decision. If publishing an offline-only preview before hosted gates are met, clearly identify remote components as experimental and do not advertise production readiness.

## Staging verification before public hosting

Provision a test GitHub App and a separate Cloudflare account/database/bucket/queue namespace or a local dedicated Compose instance. Use synthetic private repositories owned by test accounts. Verify authorization removal during queued/running scans, actual scoped grants, token rotation, network restrictions, disposal after failed scans, report retrieval and deletion, scheduling and recovery. Measure resource usage under concurrent work and independently review the runner trust boundary. Confirm retention and backup handling. Do not use real customer private repositories for this verification.

## Post-release portfolio audit

The subsequent portfolio-wide security and compatibility audit is a separate project. Do not infer that passing Git Insights CI verifies other repositories.
