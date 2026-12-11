# Git Insights

An open-source repository intelligence platform for local Git repositories and public or authorized private GitHub repositories.

**Development status:** The offline CLI is the first implemented component. GitHub App integration, remote scans, web dashboards, and hosted/self-hosted deployment are planned, not yet available. See the [implementation plan](docs/implementation-plan.md).

The offline CLI has no runtime Python dependencies and requires no account or API token. The MIT-licensed project has no commercial usage restrictions, paid feature gates or license checks. Voluntary [GitHub sponsorship](https://github.com/sponsors/mtcxdev) is welcome but never required.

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
```

| Command | Description |
| --- | --- |
| overview | Commit count, contributor count, earliest and latest author dates |
| contributors | Commit counts grouped by case-insensitive author email |
| activity | Commit counts by UTC day, ISO week or month |
| churn | Per-path additions, deletions, commit counts and binary changes |

All reports use commits reachable from the current HEAD, including merges in commit counts. Churn excludes merge diffs and does not follow renames (a rename is a deletion and addition). Shallow history is flagged and may include boundary artifacts in churn. Partial clones are rejected. Date filters are inclusive UTC author dates. Activity includes active periods only. Uncommitted changes are excluded. Empty repositories return empty reports or zero counts.

JSON has a versioned envelope with command, HEAD, shallow status and result. Reports include contributor email addresses and repository paths where relevant; review them before sharing. Git Insights invokes Git with argument arrays, disables external diff/textconv and does not initiate network operations. Use trusted local repositories and keep Git updated.

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
```

CI covers Linux, Windows and macOS with a representative Python version matrix. The initial implementation favors clarity over optimization: churn runs a local Git diff for each selected commit and may be slow for large histories.

MIT licensed. See [LICENSE](LICENSE).
