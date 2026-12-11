"""Validate GitHub deliveries; durable event processing belongs to the control plane."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import dataclass

from .github import GitHubError

MAX_BODY = 2 * 1024 * 1024
EVENTS = frozenset(("push", "installation", "installation_repositories",
                    "github_app_authorization", "repository", "ping"))


@dataclass(frozen=True)
class Delivery:
    id: str
    event: str
    action: str | None
    installation_id: int | None
    repository_ids: tuple[int, ...]
    body_sha256: str


def verify_delivery(body: bytes, headers: dict[str, str], secret: bytes) -> Delivery:
    if not secret or len(body) > MAX_BODY:
        raise GitHubError("Invalid webhook configuration or body size.")
    headers = {k.lower(): v for k, v in headers.items()}
    signature = headers.get("x-hub-signature-256", "")
    expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
    if not re.fullmatch(r"sha256=[0-9a-f]{64}", signature) or not hmac.compare_digest(expected, signature):
        raise GitHubError("Invalid webhook signature.")
    delivery_id = headers.get("x-github-delivery", "")
    event = headers.get("x-github-event", "")
    if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", delivery_id):
        raise GitHubError("Invalid webhook delivery ID.")
    if event not in EVENTS:
        raise GitHubError("Unsupported webhook event.")
    try:
        obj = json.loads(body)
        if not isinstance(obj, dict):
            raise ValueError
        action = obj.get("action")
        if action is not None and not isinstance(action, str):
            raise ValueError
        installation = obj.get("installation")
        iid = installation["id"] if installation is not None else None
        if iid is not None and (type(iid) is not int or iid <= 0):
            raise ValueError
        if event in ("push", "installation", "installation_repositories", "repository") and iid is None:
            raise ValueError
        rows = []
        if "repository" in obj:
            rows.append(obj["repository"])
        for key in ("repositories", "repositories_added", "repositories_removed"):
            if key in obj:
                if not isinstance(obj[key], list):
                    raise ValueError
                rows.extend(obj[key])
        raw_ids = [row["id"] for row in rows]
        if any(type(i) is not int or i <= 0 for i in raw_ids):
            raise ValueError
        ids = tuple(sorted(set(raw_ids)))
    except (ValueError, KeyError, TypeError, UnicodeError, RecursionError):
        raise GitHubError("Invalid webhook payload.") from None
    return Delivery(delivery_id.lower(), event, action, iid, ids, hashlib.sha256(body).hexdigest())
