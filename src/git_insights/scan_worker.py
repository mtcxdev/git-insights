"""Internal Linux worker; started only by the remote scan supervisor."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

from .github import GitHubClient, repository_path
from .reports import ReportOptions, build_report, LOCAL_ONLY
from .advanced import engineering
from .repository import Repository
from .scan import ScanError, ScanLimits


def git_env(root: Path) -> dict[str, str]:
    return {"PATH": os.defpath, "HOME": str(root), "XDG_CONFIG_HOME": str(root),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https",
            "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_REPLACE_OBJECTS": "1", "LC_ALL": "C"}


def run_git(root: Path, args: list[str], env: dict[str, str]) -> None:
    result = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull,
                             "-c", "pack.threads=1", "-c", "pack.windowMemory=16m",
                             "-c", "core.deltaBaseCacheLimit=16m", "-c", "core.packedGitLimit=32m",
                             "-c", "core.packedGitWindowSize=8m", "-c", "fetch.unpackLimit=1",
                             "-c", "http.followRedirects=false",
                             "-c", "fetch.fsckObjects=true",
                             "-c", "transfer.fsckObjects=true",
                             "-c", "protocol.file.allow=never",
                             "-c", "credential.helper=", *args],
                            cwd=root, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            check=False)
    if result.returncode:
        raise ScanError("Git fetch or initialization failed.")


def fetch_snapshot(root: Path, full_name: str, revision: str, token: str) -> Path:
    import base64
    owner, _, name = full_name.partition("/")
    repository_path(owner, name)
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ScanError("Invalid snapshot SHA.")
    if not token or any(not 33 <= ord(c) <= 126 for c in token):
        raise ScanError("Invalid scan credential.")
    env = git_env(root)
    run_git(root, ["init", "--bare", "--template=", "repo.git"], env)
    # GitHub App tokens authenticate HTTPS Git using x-access-token.
    # Use process-local config, not URL, argv, disk config or credential helpers.
    auth = base64.b64encode(("x-access-token:" + token).encode()).decode()
    fetch_env = dict(env, GIT_CONFIG_COUNT="1",
                     GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                     GIT_CONFIG_VALUE_0="Authorization: Basic " + auth)
    run_git(root, ["-C", "repo.git", "fetch", "--no-tags", "--no-recurse-submodules",
                   "--no-auto-gc", "--no-write-fetch-head",
                   "https://github.com/" + full_name + ".git",
                   revision + ":refs/heads/scan"], fetch_env)
    run_git(root, ["-C", "repo.git", "symbolic-ref", "HEAD", "refs/heads/scan"], env)
    return root / "repo.git"


def analyze_snapshot(root: Path, request: dict, *, fetch=fetch_snapshot,
                     client_factory=GitHubClient) -> dict:
    """Internal injection points for local fixture tests; not exposed over an API."""
    token = request["token"]
    owner, _, name = request["full_name"].partition("/")
    repository_path(owner, name)
    revision = request["revision"]
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ScanError("Invalid snapshot SHA.")
    info = client_factory(token).repository(owner, name)
    if (info.id != request["repository_id"] or
            info.full_name.casefold() != request["full_name"].casefold()):
        raise ScanError("Repository identity changed; reauthorize the scan.")
    limits = ScanLimits(**request["limits"])
    if info.size_kib * 1024 > limits.disk_bytes:
        raise ScanError("Repository exceeds scan admission size.")
    # Restrict inherited configuration for subsequent local analysis too.
    os.environ.update(git_env(root))
    path = fetch(root, info.full_name, revision, token)
    repo = Repository(path, timeout=min(120, limits.seconds),
                      output_limit=min(limits.report_bytes, 64 * 1024 * 1024),
                      isolated=True)
    if not repo.bare or repo.head != revision or repo.shallow:
        raise ScanError("Fetched repository does not match the complete requested snapshot.")
    values = dict(request["options"])
    for key in ("since", "until"):
        if values.get(key):
            values[key] = date.fromisoformat(values[key])
    values["paths"] = tuple(values.get("paths", ()))
    options = ReportOptions(**values)
    if options.revision != revision or options.all_refs or options.command in LOCAL_ONLY:
        raise ScanError("Unsupported remote report scope.")
    metadata = {"repository_id": info.id, "full_name": info.full_name,
                "size_kib": info.size_kib, "private": getattr(info, "private", None),
                "default_branch": getattr(info, "default_branch", None),
                "archived": getattr(info, "archived", None),
                "created_at": getattr(info, "created_at", None),
                "pushed_at": getattr(info, "pushed_at", None)}
    extra = None
    if options.command in ("engineering", "comprehensive"):
        # Cap live API work independently of the immutable snapshot. Missing
        # permissions or pagination budget must not manufacture zero counts.
        client = (GitHubClient(token, max_pages=3, timeout=5, max_retries=0, max_wait=0)
                  if options.command == "comprehensive" and client_factory is GitHubClient
                  else client_factory(token))
        extra = engineering(client, owner, name, since=options.since, until=options.until)
    return build_report(repo, options, remote_metadata=metadata, engineering_data=extra)


def main() -> int:
    try:
        import resource
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ScanError("Oversized worker input.")
        request = json.loads(raw)
        limits = ScanLimits(**request["limits"])
        # Per-process limits; deployment additionally needs aggregate cgroup and disk quotas.
        for kind, amount in ((resource.RLIMIT_AS, limits.memory_bytes),
                             (resource.RLIMIT_CPU, limits.cpu_seconds),
                             (resource.RLIMIT_FSIZE, limits.disk_bytes),
                             (resource.RLIMIT_CORE, 0)):
            _, hard = resource.getrlimit(kind)
            cap = amount if hard == resource.RLIM_INFINITY else min(amount, hard)
            resource.setrlimit(kind, (cap, cap))
        report = analyze_snapshot(Path.cwd(), request)
        raw = json.dumps(report, ensure_ascii=True, separators=(",", ":")).encode()
        if len(raw) > limits.report_bytes:
            raise ScanError("Report exceeds its size budget.")
        sys.stdout.buffer.write(raw)
        return 0
    except Exception:
        # Never print request data, credentials, private paths or subprocess errors.
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
