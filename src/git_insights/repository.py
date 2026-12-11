"""Read-only access to local Git history."""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(Exception):
    """Git is unavailable or a repository could not be read."""


@dataclass(frozen=True)
class Commit:
    sha: str
    name: str
    email: str
    date: str


@dataclass(frozen=True)
class Change:
    path: str
    added: int | None
    deleted: int | None


def decode(value: bytes) -> str:
    return value.decode("utf-8", errors="replace")


class Repository:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_dir():
            raise GitError("Repository path must be an existing directory.")
        self.git = shutil.which("git")
        if not self.git:
            raise GitError("Git is not installed or not on PATH.")
        self.env = {k: v for k, v in os.environ.items()
                    if not k.upper().startswith("GIT_")}
        self.env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0",
                        GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
                        GIT_ALLOW_PROTOCOL="", LC_ALL="C")
        self.run("rev-parse", "--git-dir")
        if self.run("config", "--local", "--get-regexp",
                    r"^(extensions\.partialclone|remote\..*\.promisor)$",
                    allowed=(0, 1)).strip():
            raise GitError("Partial clones are unsupported; use a complete local clone.")
        self.shallow = self.run("rev-parse", "--is-shallow-repository").strip() == b"true"
        # Distinguish an unborn branch from other history errors.
        head = self.run("rev-parse", "--verify", "--quiet", "HEAD", allowed=(0, 1))
        self.head = decode(head).strip() or None

    def run(self, *args: str, allowed: tuple[int, ...] = (0,)) -> bytes:
        command = [self.git, "--no-pager", "-c", "core.quotePath=false",
                   "-c", "log.showSignature=false", "-C", str(self.path), *args]
        try:
            proc = subprocess.run(command, env=self.env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  timeout=120, check=False)
        except subprocess.TimeoutExpired as exc:
            raise GitError("Git command timed out after 120 seconds.") from exc
        except OSError as exc:
            raise GitError("Unable to execute Git.") from exc
        if proc.returncode not in allowed:
            raise GitError(decode(proc.stderr).strip() or "Git command failed.")
        return proc.stdout

    def commits(self) -> list[Commit]:
        if not self.head:
            return []
        raw = self.run("log", "-z", "--no-show-signature", "--no-notes",
                       "--no-decorate", "--format=%H%x00%an%x00%ae%x00%aI",
                       self.head, "--")
        fields = raw.split(b"\0")
        if fields and fields[-1] == b"":
            fields.pop()
        if len(fields) % 4:
            raise GitError("Unexpected Git log output.")
        return [Commit(*(decode(v) for v in fields[i:i+4]))
                for i in range(0, len(fields), 4)]

    def changes(self, sha: str) -> list[Change]:
        # sha originates from Git; -- terminates revision arguments.
        raw = self.run("diff-tree", "--root", "--no-commit-id", "-r",
                       "--numstat", "-z", "--no-renames", "--no-ext-diff",
                       "--no-textconv", sha, "--")
        result = []
        for record in raw.split(b"\0"):
            if not record:
                continue
            try:
                added, deleted, path = record.split(b"\t", 2)
                result.append(Change(decode(path),
                                     None if added == b"-" else int(added),
                                     None if deleted == b"-" else int(deleted)))
            except ValueError as exc:
                raise GitError("Unexpected Git diff output.") from exc
        return result
