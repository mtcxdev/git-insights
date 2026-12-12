# Advanced analytics

Commands:
- hotspots: rank files by count of touching non-merge commits, then added plus deleted lines. Binary changes count toward frequency, not line churn.
- health: contribution concentration (top one/three commit shares and minimum authors accounting for half of commits), active days. Not a code-quality score or individual performance assessment.
- branches --base main --stale-days 90: local/remote-tracking ref divergence relative to base (default selected revision), last committer date and inactivity threshold. Merged means target is reachable from base. Shallow divergence is unavailable.
- releases: chronological commit-tag inventory with intervals. Annotated tags use tagger date, lightweight tags use commit committer date. These are not GitHub Release objects.
- compare --base v1 --revision main: symmetric reachable commit differences and ancestry relationship; complete history required.
- engineering: GitHub PR, issue and workflow summaries for created-date cohorts, with current states and median merge/close times. Workflow success rate is success / (success + failure); elapsed time from start to last update is a proxy, not exact execution duration. Null indicates no denominator or missing data. GitHub-only sections are unavailable locally. Missing permissions, pagination errors and rate limits produce explicit unavailable sections, not fabricated zeros.

Hotspots and health are shared by local and single-snapshot remote modes. Branches, releases and compare require multiple refs or revisions and remain local-only until remote ref snapshot support is added. Engineering data is read at scan time rather than reconstructed historically at the selected Git SHA. The dispatcher must request optional read permissions for pull requests, issues and actions; without them sections may be unavailable. PR review timing, GitHub Release objects, cross-repository comparisons and exhaustive historical data are deferred. API retention and pagination can limit coverage; successful retrieval does not imply complete lifetime history.
