# Security policy

Git Insights is pre-release software. The local CLI and development backend are under active review; the hosted and self-hosted remote scanner is not approved for processing untrusted multi-tenant private repositories.

## Reporting vulnerabilities

Please use the repository Security tab's private vulnerability reporting feature if available. Otherwise contact the maintainer at devmtcx@gmail.com with the subject "Git Insights security report". Avoid posting exploitable details, repository contents, credentials or private reports in public issues. Include the affected commit/version, deployment mode, a minimal synthetic reproduction and impact. Do not access other users' data to demonstrate a finding.

There is no guaranteed response SLA. Coordinate disclosure with the maintainer and avoid disrupting any service.

## Operational restrictions

Use dedicated test installations and synthetic repositories for remote development. Keep Git and dependencies patched, use HTTPS and least-privilege GitHub App permissions, and protect session, runner and broker secrets. Do not expose internal routes or public R2 buckets. Follow docs/hosted-operations.md and docs/security-compatibility.md. No production security certification is implied by passing tests.
