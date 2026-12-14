"""Server-side GitHub App authorization primitives; no implicit credential lookup."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from .github import API_VERSION, GitHubError, NoRedirect, object_value, field as get_field

API = "https://api.github.com"
OAUTH = "https://github.com/login/oauth/access_token"
AUTHORIZE = "https://github.com/login/oauth/authorize"
READ_PERMISSIONS = frozenset(("metadata", "contents", "pull_requests", "issues", "actions"))
API_PATH = re.compile(r"/(?:user|user/installations(?:/[1-9][0-9]*/repositories)?|app/installations/[1-9][0-9]*(?:/access_tokens)?)")
MAX_RESPONSE = 8 * 1024 * 1024


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def positive_id(value: int) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("Expected positive GitHub ID.")
    return value


def credential(value: str) -> str:
    if not isinstance(value, str) or not value or any(not 33 <= ord(c) <= 126 for c in value):
        raise GitHubError("Invalid GitHub credential.")
    return value


def rs256_sign(key_pem: bytes, message: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    key = serialization.load_pem_private_key(key_pem, password=None)
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise ValueError("GitHub App requires an RSA key of at least 2048 bits.")
    return key.sign(message, padding.PKCS1v15(), hashes.SHA256())


def app_jwt(app_id: int, key_pem: bytes, *, now: float | None = None,
            signer: Callable = rs256_sign) -> str:
    positive_id(app_id)
    stamp = int(time.time() if now is None else now)
    header = b64url(b'{"alg":"RS256","typ":"JWT"}')
    payload = b64url(json.dumps({"iat": stamp - 60, "exp": stamp + 540,
                                 "iss": str(app_id)}, separators=(",", ":")).encode())
    message = (header + "." + payload).encode("ascii")
    return message.decode("ascii") + "." + b64url(signer(key_pem, message))


@dataclass(frozen=True)
class OAuthAttempt:
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    browser_session: str = field(repr=False)
    expires_at: float


class OAuthStateStore(Protocol):
    def save(self, attempt: OAuthAttempt) -> None: ...
    def consume(self, state: str, browser_session: str, now: float) -> OAuthAttempt | None:
        """Atomically consume a valid unexpired state bound to this browser session."""
        ...


@dataclass(frozen=True)
class UserTokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    refresh_expires_at: float


@dataclass(frozen=True)
class InstallationToken:
    token: str = field(repr=False)
    expires_at: float
    installation_id: int
    repository_id: int


@dataclass(frozen=True)
class Identity:
    id: int
    login: str


@dataclass(frozen=True)
class AuthorizedRepository:
    installation_id: int
    repository_id: int
    full_name: str
    private: bool


def request_json(method: str, url: str, headers: dict, payload: dict | None,
                 timeout: float) -> dict:
    parts = urlsplit(url)
    valid_api = (parts.scheme == "https" and parts.netloc == "api.github.com"
                 and not parts.fragment and API_PATH.fullmatch(parts.path))
    valid_oauth = url == OAUTH and method == "POST"
    if not (valid_api or valid_oauth) or method not in ("GET", "POST"):
        raise GitHubError("Unapproved GitHub authentication endpoint.")
    if valid_api and ((method == "POST") != parts.path.endswith("/access_tokens")):
        raise GitHubError("Unapproved GitHub authentication method.")
    data = None if payload is None else json.dumps(payload).encode()
    opener = build_opener(NoRedirect(), ProxyHandler({}))
    req = Request(url, method=method, headers=headers, data=data)
    try:
        with opener.open(req, timeout=timeout) as stream:
            body = stream.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise GitHubError("GitHub authentication response too large.")
        return object_value(json.loads(body))
    except HTTPError as exc:
        status = exc.code
        exc.close()
        raise GitHubError(f"GitHub authentication request failed (HTTP {status}).", status=status) from None
    except (URLError, OSError, ValueError, RecursionError):
        raise GitHubError("GitHub authentication connection or response failed.") from None


class GitHubApp:
    def __init__(self, *, app_id: int, client_id: str, client_secret: str,
                 private_key: bytes, callback_url: str, transport: Callable = request_json,
                 signer: Callable = rs256_sign, clock: Callable = time.time):
        self.app_id = positive_id(app_id)
        self.client_id = credential(client_id)
        self._client_secret = credential(client_secret)
        if not private_key:
            raise ValueError("GitHub App private key is required.")
        self._private_key = private_key
        parts = urlsplit(callback_url)
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.fragment or parts.query):
            raise ValueError("OAuth callback must be a fixed HTTPS URL.")
        self.callback_url = callback_url
        self.transport, self.signer, self.clock = transport, signer, clock

    def _request(self, method: str, url: str, token: str | None = None,
                 payload: dict | None = None) -> dict:
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "User-Agent": "git-insights/0.1"}
        if url.startswith(API + "/"):
            headers["Accept"] = "application/vnd.github+json"
            headers["X-GitHub-Api-Version"] = API_VERSION
        if token is not None:
            headers["Authorization"] = "Bearer " + credential(token)
        return object_value(self.transport(method, url, headers, payload, 20))

    def begin_login(self, store: OAuthStateStore, browser_session: str) -> str:
        if not browser_session:
            raise ValueError("A server-generated browser session is required.")
        attempt = OAuthAttempt(secrets.token_urlsafe(32), secrets.token_urlsafe(48),
                               browser_session, self.clock() + 600)
        store.save(attempt)
        return AUTHORIZE + "?" + urlencode({
            "client_id": self.client_id, "redirect_uri": self.callback_url,
            "state": attempt.state, "code_challenge": b64url(hashlib.sha256(attempt.verifier.encode()).digest()),
            "code_challenge_method": "S256", "scope": "offline_access"})

    def finish_login(self, store: OAuthStateStore, browser_session: str,
                     state: str, code: str) -> UserTokens:
        if not state or not browser_session or not code:
            raise GitHubError("Invalid or expired login attempt.")
        attempt = store.consume(state, browser_session, self.clock())
        if (attempt is None or attempt.expires_at <= self.clock()
                or not hmac.compare_digest(attempt.state.encode(), state.encode())
                or not hmac.compare_digest(attempt.browser_session.encode(), browser_session.encode())):
            raise GitHubError("Invalid or expired login attempt.")
        return self._exchange({"code": credential(code), "redirect_uri": self.callback_url,
                               "code_verifier": attempt.verifier})

    def refresh(self, refresh_token: str) -> UserTokens:
        return self._exchange({"grant_type": "refresh_token",
                               "refresh_token": credential(refresh_token)})

    def _exchange(self, params: dict) -> UserTokens:
        result = self._request("POST", OAUTH, payload={
            "client_id": self.client_id, "client_secret": self._client_secret, **params})
        if "error" in result:
            raise GitHubError("GitHub rejected the authorization exchange.")
        token = credential(get_field(result, "access_token", str))
        lifetime = get_field(result, "expires_in", int)
        refresh = credential(get_field(result, "refresh_token", str))
        refresh_lifetime = get_field(result, "refresh_token_expires_in", int)
        if lifetime <= 0 or refresh_lifetime <= 0:
            raise GitHubError("Expected expiring GitHub user credentials.")
        now = self.clock()
        return UserTokens(token, refresh, now + lifetime, now + refresh_lifetime)

    def identity(self, user_token: str) -> Identity:
        result = self._request("GET", API + "/user", user_token)
        return Identity(positive_id(get_field(result, "id", int)), get_field(result, "login", str))

    def _list(self, path: str, key: str, user_token: str):
        seen = set()
        for page in range(1, 101):
            result = self._request("GET", API + path + "?" + urlencode({"per_page": 100, "page": page}),
                                   user_token)
            total = get_field(result, "total_count", int)
            rows = get_field(result, key, list)
            if total < 0 or len(rows) > 100:
                raise GitHubError("Invalid GitHub list response.")
            for row in rows:
                row = object_value(row)
                rid = positive_id(get_field(row, "id", int))
                if rid in seen:
                    raise GitHubError("GitHub pagination changed; retry discovery.")
                seen.add(rid)
                yield row
            if len(seen) == total:
                return
            if len(rows) < 100 or len(seen) > total:
                raise GitHubError("GitHub discovery list is incomplete.")
        raise GitHubError("GitHub discovery exceeded its page limit.")

    def installations(self, user_token: str) -> list[dict]:
        return [{"id": x["id"], "account": get_field(object_value(x.get("account")), "login", str)}
                for x in self._list("/user/installations", "installations", user_token)
                if x.get("app_id") == self.app_id and x.get("suspended_at") is None]

    def repositories(self, user_token: str, installation_id: int) -> list[AuthorizedRepository]:
        iid = positive_id(installation_id)
        if iid not in {x["id"] for x in self.installations(user_token)}:
            raise GitHubError("Installation is not accessible to this user.")
        return [AuthorizedRepository(iid, positive_id(get_field(x, "id", int)),
                                     get_field(x, "full_name", str), get_field(x, "private", bool))
                for x in self._list(f"/user/installations/{iid}/repositories", "repositories", user_token)]

    def authorize(self, user_token: str, expected_user_id: int,
                  installation_id: int, repository_id: int) -> AuthorizedRepository:
        positive_id(expected_user_id)
        positive_id(repository_id)
        if self.identity(user_token).id != expected_user_id:
            raise GitHubError("GitHub identity does not match the session.")
        for repo in self.repositories(user_token, installation_id):
            if repo.repository_id == repository_id:
                return repo
        raise GitHubError("Repository is not accessible to this user and installation.")

    def issue_scan_token(self, user_token: str, expected_user_id: int, installation_id: int,
                         repository_id: int, *, permissions=("contents",), optional_permissions=()) -> InstallationToken:
        requested = set(permissions) | {"metadata", "contents"}
        optional = set(optional_permissions)
        if not (requested | optional) <= READ_PERMISSIONS:
            raise ValueError("Unsupported scan permission.")
        repo = self.authorize(user_token, expected_user_id, installation_id, repository_id)
        jwt = app_jwt(self.app_id, self._private_key, now=self.clock(), signer=self.signer)
        path = API + f"/app/installations/{repo.installation_id}"
        installation = self._request("GET", path, jwt)
        if (get_field(installation, "id", int) != repo.installation_id
                or installation.get("app_id") != self.app_id
                or installation.get("suspended_at") is not None):
            raise GitHubError("Installation is no longer active.")
        configured = installation.get("permissions") or {}
        requested |= {p for p in optional if configured.get(p) in ("read", "write")}
        result = self._request("POST", path + "/access_tokens", jwt, {
            "repository_ids": [repo.repository_id],
            "permissions": {p: "read" for p in sorted(requested)}})
        granted = get_field(result, "permissions", dict)
        if any(p not in requested or v != "read" for p, v in granted.items()) or not requested <= set(granted):
            raise GitHubError("GitHub returned unexpected installation permissions.")
        repos = get_field(result, "repositories", list)
        if len(repos) != 1 or object_value(repos[0]).get("id") != repo.repository_id:
            raise GitHubError("GitHub returned unexpected installation repository scope.")
        try:
            expires = datetime.fromisoformat(get_field(result, "expires_at", str).replace("Z", "+00:00"))
            if expires.tzinfo is None:
                raise ValueError
            deadline = expires.timestamp()
        except ValueError:
            raise GitHubError("Invalid installation token expiry.") from None
        now = self.clock()
        if not now < deadline <= now + 3700:
            raise GitHubError("Unexpected installation token lifetime.")
        return InstallationToken(credential(get_field(result, "token", str)), deadline,
                                 repo.installation_id, repo.repository_id)
