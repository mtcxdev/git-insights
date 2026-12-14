"""Supervise one short-lived Linux scan process.

This is process isolation and resource supervision, not an OS security sandbox.
Production must run this inside a dedicated, quota-enforced container.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Callable

from .github import repository_path
from .github_app import AuthorizedRepository, InstallationToken
from .reports import ReportOptions, LOCAL_ONLY
from .comprehensive import valid_comprehensive


class ScanError(Exception):
    pass


class ScanCancelled(ScanError):
    pass


@dataclass(frozen=True)
class ScanLimits:
    seconds: int = 300
    disk_bytes: int = 512 * 1024 * 1024
    memory_bytes: int = 512 * 1024 * 1024
    report_bytes: int = 16 * 1024 * 1024
    cpu_seconds: int = 120

    def __post_init__(self):
        for value in asdict(self).values():
            if type(value) is not int or value <= 0:
                raise ValueError("Scan limits must be positive integers.")
        if self.report_bytes > self.disk_bytes:
            raise ValueError("Report limit exceeds disk limit.")


def directory_size(root: Path) -> int:
    total = 0
    for directory, _, files in os.walk(root, followlinks=False):
        for name in files:
            try:
                total += (Path(directory) / name).lstat().st_size
            except FileNotFoundError:
                continue
    return total


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


def supervise(command: list[str], payload: bytes, root: Path, limits: ScanLimits,
              cancelled: Callable[[], bool], *, env: dict[str, str]) -> bytes:
    """Run a child in a process group; output and repository files share a disk budget."""
    if sys.platform != "linux":
        raise ScanError("Remote scanning requires Linux.")
    if len(payload) > 65536:
        raise ScanError("Scan request exceeds its size limit.")
    if cancelled():
        raise ScanCancelled("Scan cancelled.")
    deadline = time.monotonic() + limits.seconds
    # Input stays in a pipe; secrets never appear in command arguments or files.
    with (root / "result.json").open("w+b") as output:
        try:
            proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=output,
                                    stderr=subprocess.DEVNULL, env=env, cwd=root,
                                    start_new_session=True)
        except OSError:
            raise ScanError("Unable to start scan worker.") from None
        try:
            # Requests are bounded, and the worker consumes stdin before processing.
            # Use a nonblocking pipe so even a stalled child cannot defeat the deadline.
            fd = proc.stdin.fileno()
            os.set_blocking(fd, False)
            offset = 0
            next_disk_check = 0.0
            while True:
                if cancelled():
                    raise ScanCancelled("Scan cancelled.")
                if time.monotonic() >= deadline:
                    raise ScanError("Scan exceeded its time limit.")
                # Hard aggregate disk quota is enforced by the container tmpfs.
                # Avoid walking a large tree twenty times per second.
                now = time.monotonic()
                if now >= next_disk_check:
                    if directory_size(root) > limits.disk_bytes:
                        raise ScanError("Scan exceeded its disk budget.")
                    next_disk_check = now + 0.5
                if output.fileno() >= 0 and os.fstat(output.fileno()).st_size > limits.report_bytes:
                    raise ScanError("Scan exceeded its report size limit.")
                if offset < len(payload):
                    try:
                        offset += os.write(fd, payload[offset:])
                    except BlockingIOError:
                        pass
                    except BrokenPipeError:
                        offset = len(payload)
                if offset == len(payload) and not proc.stdin.closed:
                    proc.stdin.close()
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
            if proc.returncode != 0:
                raise ScanError("Scan worker failed; no report was retained.")
            if cancelled():
                raise ScanCancelled("Scan cancelled.")
            if directory_size(root) > limits.disk_bytes:
                raise ScanError("Scan exceeded its disk budget.")
            output.seek(0)
            result = output.read(limits.report_bytes + 1)
            if len(result) > limits.report_bytes:
                raise ScanError("Scan exceeded its report size limit.")
            return result
        finally:
            if not proc.stdin.closed:
                proc.stdin.close()
            _kill_group(proc)


def scan(repo: AuthorizedRepository, token: InstallationToken, revision: str,
         options: ReportOptions, *, limits: ScanLimits = ScanLimits(),
         cancelled: Callable[[], bool] = lambda: False,
         scratch: Path | None = None) -> dict:
    """Analyze one already-authorized repository and one exact GitHub commit SHA."""
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Remote scans require a full GitHub commit SHA.")
    if (repo.repository_id != token.repository_id or
            repo.installation_id != token.installation_id):
        raise ScanError("Credential scope does not match the requested repository.")
    if token.expires_at <= time.time() + limits.seconds:
        raise ScanError("Scan credential expires too soon.")
    if options.all_refs or options.command in LOCAL_ONLY:
        raise ValueError("Remote snapshot scans do not support ref inventory or all-ref history.")
    if options.revision is not None and options.revision != revision:
        raise ValueError("Report revision differs from the authorized snapshot.")
    owner, sep, name = repo.full_name.partition("/")
    if not sep:
        raise ValueError("Invalid repository name.")
    repository_path(owner, name)
    opts = asdict(replace(options, revision=revision))
    for k in ("since", "until"):
        if opts[k] is not None:
            opts[k] = opts[k].isoformat()
    payload = json.dumps({"repository_id": repo.repository_id,
                          "full_name": repo.full_name, "token": token.token,
                          "revision": revision, "options": opts,
                          "limits": asdict(limits)}).encode("utf-8")
    # Do not inherit cloud credentials, Git config, proxy or Python injection variables.
    env = {"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONUTF8": "1"}
    with tempfile.TemporaryDirectory(prefix="git-insights-scan-", dir=scratch) as directory:
        raw = supervise([sys.executable, "-I", "-m", "git_insights.scan_worker"],
                        payload, Path(directory), limits, cancelled, env=env)
        try:
            report = json.loads(raw)
        except (ValueError, UnicodeError):
            raise ScanError("Invalid scan worker response.") from None
        if options.command == "comprehensive":
            if not valid_comprehensive(report, revision, repo.repository_id):
                raise ScanError("Invalid comprehensive scan evidence.")
            return report
        if (not isinstance(report, dict) or report.get("schema_version") != 1
                or report.get("command") != options.command
                or not isinstance(report.get("scope"), dict)
                or report["scope"].get("resolved_revision") != revision):
            raise ScanError("Scan worker returned a different snapshot.")
        return report
