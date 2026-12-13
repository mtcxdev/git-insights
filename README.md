# Git Insights

An open-source repository intelligence platform for local Git repositories and public or authorized private GitHub repositories.

**Development status:** The offline CLI and backend scanning components are in development. GitHub REST/App, Linux remote snapshots, API/service, sessions, job dispatch and scheduling modules exist. The full hosted workflow, dashboards and deployment have not been validated or released. See [remote scanner](docs/remote-scanner.md). See [GitHub App setup](docs/github-app.md). See the [implementation plan](docs/implementation-plan.md).

The offline CLI has no runtime Python dependencies and requires no account or API token. The MIT-licensed project has no commercial usage restrictions, paid feature gates or license checks. Voluntary [GitHub sponsorship](https://github.com/sponsors/mtcxdev) is welcome but never required.

## Architecture

**Runtime:** Python local CLI and in-development GitHub scanning components.

Local CLI → repository adapter → report engine and exports. GitHub REST/App primitives, remote snapshot scanning, service and dispatcher modules are being developed separately. The hosted workflow and UI are not treated as released.

## Capabilities

Inspect local history, contributor activity, churn and refs. Use the documented development interfaces only where implemented; hosted remote scanning is still under development.

## Get started

```sh
git clone --branch foundation https://github.com/mtcxdev/git-insights.git
cd git-insights
python -m pip install .
git-insights --help
```

## Installation

Requires Python 3.10+ and Git on PATH. Install from a checkout:

```sh
python -m pip install .
git-insights --help
```

## Usage

```sh
git-insights overview
git-insights contributors --limit 10
git-insights activity --group week --since 2024-01-01
git-insights churn --limit 20 --repo "/path/to/repository"
git-insights overview --json
git-insights overview --revision v1.0
git-insights contributors --all --author alice
git-insights churn --path src --path tests --format json
git-insights refs
```

| Command | Description |
| --- | --- |
| overview | Commit count, contributor count, earliest and latest author dates |
| contributors | Commit counts grouped by case-insensitive author email |
| activity | Commit counts by UTC day, ISO week or month |
| churn | Per-path additions, deletions, commit counts and binary changes |
| refs | Local branches, remote-tracking refs and tags |

History reports default to commits reachable from HEAD, including merges in commit counts. Use --revision (alias --branch) to select a commit-ish or --all for unique commits reachable from all local refs. No network fetch is performed. --author matches a case-insensitive substring of author name or email. Repeat --path for literal repository-root-relative files or directories using forward slashes. Path-filtered history follows Git's default history simplification; churn includes only matching paths. Ref inventory is independent of history filters. Churn excludes merge diffs and does not follow renames (a rename is a deletion and addition). Shallow history is flagged and may include boundary artifacts in churn. Partial clones are rejected. Date filters are inclusive UTC author dates. Activity includes active periods only. Uncommitted changes are excluded. Empty repositories return empty reports or zero counts.

JSON has a versioned envelope with command, HEAD, shallow status, scope and result. Use --format json or its --json alias. The default terminal format escapes control characters and aligns columns. Usage errors return 2, operational errors return 1, and successful reports return 0. Reports include contributor email addresses and repository paths where relevant; review them before sharing. Git Insights invokes Git with argument arrays, disables external diff/textconv and does not initiate network operations. Use trusted local repositories and keep Git updated.

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
```

CI covers Linux, Windows and macOS with a representative Python version matrix. The shared Git engine supports explicit revisions, all-ref history, ref enumeration, root-relative literal path filters, bare repositories and linked worktrees. These library features are exposed through the CLI. The reusable ReportOptions and build_report API orchestrate reports without printing; the hosted scanner will reuse this contract. Churn batches up to 128 commits per Git process. Git commands have a 120-second timeout and a 64 MiB stdout limit by default; large histories can exceed these limits and need narrower scans. Full streaming aggregation and benchmark validation are deferred to later checkpoints.

MIT licensed. See [LICENSE](LICENSE).

## Support development

This project is MIT licensed. All implemented functionality is available without a donation, paid tier or license check. If it helps you, consider [sponsoring mtcxdev on GitHub](https://github.com/sponsors/mtcxdev) to support maintenance, documentation and future improvements. Sponsorship is entirely optional.
