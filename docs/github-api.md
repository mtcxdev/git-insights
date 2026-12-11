# GitHub REST adapter

Checkpoint 4 adds a Python standard-library HTTP adapter for GitHub.com. Offline commands do not import or invoke it. Remote application code will supply an explicitly authorized, short-lived token in Checkpoint 5; no credential discovery, storage or live application login is implemented here.

Supported read endpoints: repository metadata, language byte counts, pull requests, issues (excluding PR records), and workflow runs. Responses normalize into immutable typed records. Only required metadata is retained; descriptions, comments and source content are not collected by this adapter.

Requests target api.github.com over HTTPS with an explicit API version, disabled redirects and no environment proxy discovery. Pagination follows validated next links, detects loops and raises on page cap rather than returning misleading complete results. Default caps: 100 pages, 8 MiB per response, 20-second socket timeout, two retries and 30-second maximum individual wait. Rate-limit reset or retry-after values exceeding the cap are exposed as retry_after for future queue scheduling. GitHub's list endpoints may have additional server-side result limits; scans are not yet guaranteed exhaustive or snapshot-consistent.

Permission errors and missing resources are propagated, not translated into empty analytics. The adapter does not grant access; user and installation authorization will be implemented separately. Tests use synthetic HTTP responses and never access live private repositories. GitHub Enterprise Server support is not implemented.

References: https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api and https://docs.github.com/en/rest/using-the-rest-api/troubleshooting-the-rest-api.
