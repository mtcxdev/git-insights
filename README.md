# Git Insights

A local-first, read-only CLI for Git repository statistics. No runtime Python dependencies, API tokens, server, database or telemetry.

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
