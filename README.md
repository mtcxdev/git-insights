# Git Insights

Local-first, MIT-licensed Git repository intelligence, with experimental GitHub-backed remote scans and a React dashboard.

**Release status:** 0.1.0 development candidate. The offline CLI has passed the cross-platform CI matrix. The portable backend and native Cloudflare adapters are implemented and tested with synthetic fixtures; public hosted service, real GitHub App authentication and production scanner isolation are not validated. Do not use the experimental remote service for untrusted multi-tenant private repositories.

**Hosted dashboard pilot:** https://git-insights.pages.dev/ — restricted to the deployment operator while live GitHub authentication and remote scanning are being validated. Not open for public signups.

## Install the local CLI

Requires Python 3.10 or later and Git on PATH. Use a virtual environment:

```sh
git clone https://github.com/mtcxdev/git-insights.git
cd git-insights
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows cmd: .venv\Scripts\activate.bat
python -m pip install .
git-insights --version
git-insights --help
```

The CLI has no runtime Python dependencies and does not need an account or network access for local analysis. No PyPI publication is claimed.

## Local reports

```sh
git-insights overview --repo /path/to/repository
git-insights contributors --limit 10
git-insights activity --group week --since 2026-01-01
git-insights churn --path src --format csv > churn.csv
git-insights hotspots --limit 20 --format html > hotspots.html
git-insights compare --base v1.0 --revision HEAD --json
```

| Command | Description |
| --- | --- |
| overview | Commit, contributor and tracked tree metrics |
| contributors | Contribution counts by normalized author email |
| activity | UTC day, ISO week or month activity |
| churn / hotspots | File changes and frequently changed paths |
| health | Contribution concentration and active days |
| refs / branches / releases | Local ref, branch and tag inventory |
| compare | Git revision divergence |
| engineering | GitHub-only PR, issue and workflow metrics; unavailable offline |

Reports support terminal, JSON, CSV, Markdown and standalone HTML. Use --revision or --branch for an explicit snapshot, --all for unique history across local refs, and --author or repeated --path filters on compatible history reports. Local refs, branches, releases and compare are not supported by the remote snapshot scanner.

Git history includes reachable merge commits; churn excludes merge diffs and treats renames as deletion/addition. Dates are inclusive UTC author dates. Dirty files are ignored. Shallow history is flagged, partial clones are rejected, and resource limits may require narrower scans. See [analytics contract](docs/analytics-contract.md), [advanced analytics](docs/advanced-analytics.md) and [reporting](docs/reporting.md). Report contents can include contributor email addresses and private paths; review before sharing.

## Experimental remote operation

The portable deployment uses a Python API with SQLite, a React dashboard and a separate Linux Git scanner. The native alternative uses Cloudflare Workers, D1, private R2 and Queues with a separately hosted Linux runner. Neither is approved for unrestricted multi-tenant hosting.

- [GitHub App setup](docs/github-app.md)
- [Portable Docker setup](docs/deployment.md)
- [Native Cloudflare setup](docs/native-deployment.md)
- [Render scanner setup (restricted testing)](docs/render-deployment.md)
- [HTTP API and remote CLI](docs/api.md)
- [Scheduling](docs/scheduling.md)
- [Hosted operations and privacy](docs/hosted-operations.md)
- [Security review and release blockers](docs/security-compatibility.md)
- [Release checklist](docs/release.md)

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python scripts/benchmark.py --commits 1000 --files 200 --repeats 1
```

Install the optional server/deploy extras to exercise authenticated API and service tests. For the dashboard, run npm install and npm run build in web/. CI covers Python 3.10, 3.12 and 3.14 on representative Linux, macOS and Windows runners; native Worker fixtures, container startup and Chromium checks run on Linux. See [implementation plan](docs/implementation-plan.md) for checkpoint scope. Do not commit credentials.

## License and support

[MIT](LICENSE). No paid feature gates, billing, license activation or commercial-use restriction. [GitHub sponsorship](https://github.com/sponsors/mtcxdev) is entirely optional. See [SECURITY.md](SECURITY.md) to report a vulnerability privately.

The hosted site uses `/` for the public landing page, `/signin` for GitHub sign-in and `/dashboard` for authenticated workspaces. Dashboard documents and APIs require server-side authorization; hosted access remains operator-only.
