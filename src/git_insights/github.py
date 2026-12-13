"""Read-only GitHub.com REST adapter. No credentials are discovered implicitly."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Callable, Iterator, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

BASE = "https://api.github.com"
API_VERSION = "2026-03-10"
MAX_BODY = 8 * 1024 * 1024
NAME = re.compile(r"[A-Za-z0-9_.-]+")
ENDPOINT = re.compile(r"/(?:repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+|repositories/[0-9]+)(?:/(?:pulls|issues|actions/runs|languages|commits))?")


class GitHubError(Exception):
    """Sanitized GitHub API failure, without response bodies or credentials."""

    def __init__(self, message: str, *, status: int | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_url(url: str) -> None:
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.netloc != "api.github.com" or parts.fragment
            or not ENDPOINT.fullmatch(parts.path)
            or any(x in (".", "..") for x in parts.path.split("/"))
            or any(ord(c) < 32 or ord(c) == 127 for c in url)):
        raise GitHubError("Unapproved GitHub API URL.")


def http_get(url: str, headers: Mapping[str, str], timeout: float) -> Response:
    validate_url(url)
    opener = build_opener(NoRedirect(), ProxyHandler({}))
    request = Request(url, headers=dict(headers), method="GET")
    try:
        try:
            stream = opener.open(request, timeout=timeout)
        except HTTPError as exc:
            stream = exc
        with stream:
            body = stream.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise GitHubError("GitHub response exceeds the configured size limit.")
            return Response(stream.code, dict(stream.headers.items()), body)
    except (URLError, OSError, TimeoutError) as exc:
        raise GitHubError("GitHub connection failed.") from None


def repository_path(owner: str, name: str) -> str:
    if any(not NAME.fullmatch(v) or v in (".", "..") for v in (owner, name)):
        raise ValueError("Invalid GitHub owner or repository name.")
    return f"/repos/{owner}/{name}"


def field(obj: dict, key: str, kind: type, *, nullable: bool = False):
    value = obj.get(key)
    if nullable and value is None:
        return None
    if type(value) is not kind:
        raise GitHubError(f"Unexpected GitHub response field: {key}.")
    return value


def object_value(value) -> dict:
    if not isinstance(value, dict):
        raise GitHubError("Expected a GitHub JSON object.")
    return value


@dataclass(frozen=True)
class RepositoryInfo:
    id: int
    full_name: str
    private: bool
    default_branch: str
    archived: bool
    size_kib: int
    created_at: str
    pushed_at: str | None

    @classmethod
    def from_json(cls, value):
        o = object_value(value)
        return cls(field(o, "id", int), field(o, "full_name", str),
                   field(o, "private", bool), field(o, "default_branch", str),
                   field(o, "archived", bool), field(o, "size", int),
                   field(o, "created_at", str), field(o, "pushed_at", str, nullable=True))


@dataclass(frozen=True)
class PullRequest:
    id: int
    number: int
    state: str
    created_at: str
    closed_at: str | None
    merged_at: str | None

    @classmethod
    def from_json(cls, value):
        o = object_value(value)
        return cls(field(o, "id", int), field(o, "number", int), field(o, "state", str),
                   field(o, "created_at", str), field(o, "closed_at", str, nullable=True),
                   field(o, "merged_at", str, nullable=True))


@dataclass(frozen=True)
class Issue:
    id: int
    number: int
    state: str
    created_at: str
    closed_at: str | None

    @classmethod
    def from_json(cls, value):
        o = object_value(value)
        return cls(field(o, "id", int), field(o, "number", int), field(o, "state", str),
                   field(o, "created_at", str), field(o, "closed_at", str, nullable=True))


@dataclass(frozen=True)
class WorkflowRun:
    id: int
    workflow_id: int
    status: str
    conclusion: str | None
    created_at: str
    updated_at: str
    run_started_at: str | None

    @classmethod
    def from_json(cls, value):
        o = object_value(value)
        return cls(field(o, "id", int), field(o, "workflow_id", int), field(o, "status", str),
                   field(o, "conclusion", str, nullable=True), field(o, "created_at", str),
                   field(o, "updated_at", str), field(o, "run_started_at", str, nullable=True))


def next_link(headers: Mapping[str, str]) -> str | None:
    for match in re.finditer(r'<([^>]+)>\s*;\s*rel="([^"]+)"', headers.get("link", "")):
        if "next" in match.group(2).split():
            return match.group(1)
    return None


class GitHubClient:
    def __init__(self, token: str | None = None, *, timeout: float = 20,
                 max_pages: int = 100, max_retries: int = 2, max_wait: float = 30,
                 transport: Callable = http_get, sleep: Callable = time.sleep,
                 clock: Callable = time.time):
        if timeout <= 0 or not 1 <= max_pages <= 1000 or not 0 <= max_retries <= 5 or max_wait < 0:
            raise ValueError("Invalid GitHub API limits.")
        if token is not None and (not token or any(not 33 <= ord(c) <= 126 for c in token)):
            raise ValueError("Invalid GitHub credential.")
        self._headers = {"Accept": "application/vnd.github+json",
                         "X-GitHub-Api-Version": API_VERSION,
                         "User-Agent": "git-insights/0.1"}
        if token:
            self._headers["Authorization"] = "Bearer " + token
        self.timeout, self.max_pages, self.max_retries, self.max_wait = timeout, max_pages, max_retries, max_wait
        self._transport, self._sleep, self._clock = transport, sleep, clock

    def _get(self, url: str):
        validate_url(url)
        for attempt in range(self.max_retries + 1):
            response = self._transport(url, self._headers.copy(), self.timeout)
            headers = {k.lower(): v for k, v in response.headers.items()}
            if len(response.body) > MAX_BODY:
                raise GitHubError("GitHub response exceeds the configured size limit.")
            if response.status == 200:
                try:
                    return json.loads(response.body), headers
                except (ValueError, UnicodeError, RecursionError):
                    raise GitHubError("Invalid GitHub JSON response.") from None
            try:
                message = json.loads(response.body).get("message", "")
            except (ValueError, AttributeError, UnicodeError, RecursionError):
                message = ""
            limited = response.status == 429 or (response.status == 403 and
                       (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers
                        or "rate limit" in str(message).lower()))
            transient = response.status in (500, 502, 503, 504)
            if not limited and not transient:
                raise GitHubError(f"GitHub request failed (HTTP {response.status}).", status=response.status)
            delay = float(60 * (2 ** attempt) if limited else 2 ** attempt)
            if headers.get("x-ratelimit-remaining") == "0" and limited:
                try:
                    delay = max(0.0, float(headers["x-ratelimit-reset"]) - self._clock()) + 1
                except (KeyError, ValueError):
                    pass
            if "retry-after" in headers:
                try:
                    retry = float(headers["retry-after"])
                    if 0 <= retry < float("inf"):
                        delay = max(delay if headers.get("x-ratelimit-remaining") == "0" else 0, retry)
                except ValueError:
                    pass
            if attempt == self.max_retries or not 0 <= delay <= self.max_wait:
                raise GitHubError("GitHub rate limited the request." if limited else "GitHub service unavailable.",
                                  status=response.status, retry_after=delay)
            self._sleep(delay)
        raise AssertionError("unreachable")

    def _pages(self, path: str, params: dict, *, key: str | None = None) -> Iterator[dict]:
        url = BASE + path + "?" + urlencode({**params, "per_page": 100})
        visited = set()
        suffix = path.split("/", 4)[-1]
        numeric_path = None
        owner, name = path.split("/")[2:4]
        for _ in range(self.max_pages):
            validate_url(url)
            p = urlsplit(url).path
            if p != path:
                match = re.fullmatch(r"/repositories/([1-9][0-9]*)/" + re.escape(suffix), p)
                if not match:
                    raise GitHubError("Unexpected GitHub pagination endpoint.")
                if numeric_path is None:
                    info = self.repository(owner, name)
                    if info.id <= 0 or info.full_name.casefold() != (owner+"/"+name).casefold():
                        raise GitHubError("Repository identity changed during pagination.")
                    numeric_path = f"/repositories/{info.id}/{suffix}"
                if p != numeric_path:
                    raise GitHubError("Unexpected GitHub pagination repository.")
            if url in visited:
                raise GitHubError("GitHub pagination loop.")
            visited.add(url)
            payload, headers = self._get(url)
            items = object_value(payload).get(key) if key else payload
            if not isinstance(items, list):
                raise GitHubError("Expected a paginated GitHub list.")
            for item in items:
                yield object_value(item)
            url = next_link(headers)
            if url is None:
                return
        raise GitHubError("GitHub pagination limit reached; results are incomplete.")

    def repository(self, owner: str, name: str) -> RepositoryInfo:
        payload, _ = self._get(BASE + repository_path(owner, name))
        return RepositoryInfo.from_json(payload)

    def default_revision(self, owner: str, name: str, expected_id: int) -> str:
        info = self.repository(owner,name)
        if info.id != expected_id:
            raise GitHubError("Repository identity changed.")
        payload, _ = self._get(BASE + repository_path(owner,name) + "/commits?" +
                               urlencode({"sha":info.default_branch,"per_page":1}))
        if not isinstance(payload,list) or len(payload)!=1:
            raise GitHubError("Default branch is unavailable.")
        sha = field(object_value(payload[0]),"sha",str)
        if not re.fullmatch(r"[a-f0-9]{40}",sha):
            raise GitHubError("Invalid commit SHA.")
        return sha

    def languages(self, owner: str, name: str) -> dict[str, int]:
        payload, _ = self._get(BASE + repository_path(owner, name) + "/languages")
        result = object_value(payload)
        if any(type(v) is not int or v < 0 for v in result.values()):
            raise GitHubError("Unexpected GitHub language counts.")
        return result

    def pull_requests(self, owner: str, name: str) -> Iterator[PullRequest]:
        for obj in self._pages(repository_path(owner, name) + "/pulls",
                               {"state": "all", "sort": "created", "direction": "asc"}):
            yield PullRequest.from_json(obj)

    def issues(self, owner: str, name: str) -> Iterator[Issue]:
        for obj in self._pages(repository_path(owner, name) + "/issues",
                               {"state": "all", "sort": "created", "direction": "asc"}):
            if "pull_request" not in obj:
                yield Issue.from_json(obj)

    def workflow_runs(self, owner: str, name: str) -> Iterator[WorkflowRun]:
        for obj in self._pages(repository_path(owner, name) + "/actions/runs", {}, key="workflow_runs"):
            yield WorkflowRun.from_json(obj)
