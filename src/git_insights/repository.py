"""Read-only access to local Git history, shared by CLI and scan workers."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator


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


@dataclass(frozen=True)
class Ref:
    name: str
    sha: str
    object_type: str
    peeled_sha: str | None
    symbolic_target: str | None


def decode(value: bytes) -> str:
    return value.decode("utf-8", errors="replace")


def valid_oid(value: str) -> bool:
    return bool(re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value))


def parse_change(record: bytes) -> Change:
    try:
        added, deleted, path = record.split(b"\t", 2)
        if (added == b"-") != (deleted == b"-") or not path:
            raise ValueError
        if added != b"-" and (not added.isdigit() or not deleted.isdigit()):
            raise ValueError
        return Change(decode(path), None if added == b"-" else int(added),
                      None if deleted == b"-" else int(deleted))
    except ValueError as exc:
        raise GitError("Unexpected Git diff output.") from exc


class Repository:
    def __init__(self, path: str | Path, *, timeout: float = 120,
                 output_limit: int = 64 * 1024 * 1024, isolated: bool = False):
        if timeout <= 0 or output_limit <= 0:
            raise ValueError("Git timeout and output limit must be positive.")
        self.timeout = timeout
        self.output_limit = output_limit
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
        if isolated:
            self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.run("rev-parse", "--git-dir")
        if self.run("config", "--local", "--get-regexp",
                    r"^(extensions\.partialclone|remote\..*\.promisor)$",
                    allowed=(0, 1)).strip():
            raise GitError("Partial clones are unsupported; use a complete local clone.")
        self.bare = self.run("rev-parse", "--is-bare-repository").strip() == b"true"
        if not self.bare:
            self.path = Path(os.fsdecode(self.run("rev-parse", "--show-toplevel").rstrip(b"\r\n")))
        self.shallow = self.run("rev-parse", "--is-shallow-repository").strip() == b"true"
        head = decode(self.run("rev-parse", "--verify", "--quiet", "HEAD",
                               allowed=(0, 1))).strip()
        if head and not valid_oid(head):
            raise GitError("Unexpected HEAD object ID.")
        self.head = head or None

    def run(self, *args: str, allowed: tuple[int, ...] = (0,),
            input_data: bytes | None = None) -> bytes:
        command = [self.git, "--no-pager", "--literal-pathspecs",
                   "-c", "core.quotePath=false", "-c", "log.showSignature=false",
                   "-C", str(self.path), *args]
        try:
            proc = subprocess.Popen(command, env=self.env,
                                    stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as exc:
            raise GitError("Unable to execute Git.") from exc

        stdout, stderr = bytearray(), bytearray()
        exceeded = threading.Event()
        read_failed = threading.Event()

        def drain(stream, buffer, limit):
            try:
                with stream:
                    while True:
                        chunk = stream.read(65536)
                        if not chunk:
                            return
                        if len(buffer) + len(chunk) > limit:
                            exceeded.set()
                            proc.kill()
                            return
                        buffer.extend(chunk)
            except OSError:
                read_failed.set()

        def write_input():
            try:
                with proc.stdin:
                    proc.stdin.write(input_data)
            except (BrokenPipeError, OSError):
                pass

        threads = [threading.Thread(target=drain, args=(proc.stdout, stdout, self.output_limit)),
                   threading.Thread(target=drain, args=(proc.stderr, stderr, min(self.output_limit, 1024 * 1024)))]
        if input_data is not None:
            threads.append(threading.Thread(target=write_input))
        for thread in threads:
            thread.start()
        timed_out = False
        try:
            proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for thread in threads:
                thread.join()
        if exceeded.is_set():
            raise GitError("Git command exceeded its output limit; narrow the scan scope.")
        if timed_out:
            raise GitError(f"Git command timed out after {self.timeout:g} seconds.")
        if read_failed.is_set():
            raise GitError("Unable to read Git command output.")
        if proc.returncode not in allowed:
            raise GitError(decode(bytes(stderr)).strip() or "Git command failed.")
        return bytes(stdout)

    def resolve(self, revision: str) -> str:
        """Resolve a single commit-ish without accepting command-line options."""
        if not revision or "\0" in revision:
            raise GitError("Invalid revision.")
        sha = decode(self.run("rev-parse", "--verify", "--end-of-options",
                              revision + "^{commit}")).strip()
        if not valid_oid(sha):
            raise GitError("Revision did not resolve to a commit.")
        return sha

    def tree_stats(self, revision: str, paths: tuple[str, ...] = ()) -> dict:
        """Count tracked entries in a commit tree without reading blob contents."""
        sha = self.resolve(revision)
        raw = self.run("ls-tree", "-r", "-z", "--full-tree", sha, "--", *(() if "." in paths else paths))
        files = symlinks = submodules = 0
        for record in raw.split(b"\0"):
            if not record:
                continue
            try:
                header, path = record.split(b"\t", 1)
                mode, kind, oid = header.split(b" ")
                if not path or not valid_oid(decode(oid)):
                    raise ValueError
                if kind == b"commit" and mode == b"160000":
                    submodules += 1
                elif kind == b"blob":
                    files += 1
                    symlinks += int(mode == b"120000")
                else:
                    raise ValueError
            except ValueError as exc:
                raise GitError("Unexpected Git tree output.") from exc
        return {"tracked_files": files, "symlinks": symlinks, "submodules": submodules}

    def refs(self) -> list[Ref]:
        """Enumerate local branches, remote-tracking refs and tags."""
        raw = self.run("for-each-ref", "--sort=refname",
                       "--format=%(refname)%00%(objectname)%00%(objecttype)%00%(*objectname)%00%(symref)",
                       "refs/heads", "refs/remotes", "refs/tags")
        result = []
        for line in raw.split(b"\n"):
            if not line:
                continue
            fields = [decode(x) for x in line.split(b"\0")]
            if len(fields) != 5 or not valid_oid(fields[1]):
                raise GitError("Unexpected Git ref output.")
            name, sha, kind, peeled, symbolic = fields
            result.append(Ref(name, sha, kind, peeled or None, symbolic or None))
        return result

    def commits(self, revision: str | None = None, *,
                paths: Iterable[str] = (), all_refs: bool = False) -> list[Commit]:
        """Read a snapshot of history in one Git invocation."""
        if revision is not None and all_refs:
            raise GitError("Choose a revision or all refs, not both.")
        if all_refs:
            # Git's --all walks commit refs, ignoring tags to non-commit objects.
            # Snapshot the reachable tip IDs with rev-list rather than accepting raw ref arguments.
            raw_tips = self.run("rev-list", "--no-walk", "--all")
            tips = list(dict.fromkeys(decode(raw_tips).splitlines()))
            if any(not valid_oid(sha) for sha in tips):
                raise GitError("Unexpected ref tip object ID.")
            if self.head and self.head not in tips:
                tips.append(self.head)
        else:
            tips = [self.resolve(revision)] if revision is not None else ([self.head] if self.head else [])
        if not tips:
            return []
        path_list = list(paths)
        if any(not p or "\0" in p for p in path_list):
            raise GitError("Invalid path filter.")
        raw = self.run("log", "-z", "--no-show-signature", "--no-notes",
                       "--no-decorate", "--format=%H%x00%an%x00%ae%x00%aI",
                       "--stdin", "--", *path_list,
                       input_data=("\n".join(tips) + "\n").encode("ascii"))
        fields = raw.split(b"\0")
        if fields and fields[-1] == b"":
            fields.pop()
        if len(fields) % 4:
            raise GitError("Unexpected Git log output.")
        result = [Commit(*(decode(v) for v in fields[i:i+4]))
                  for i in range(0, len(fields), 4)]
        if any(not valid_oid(c.sha) for c in result):
            raise GitError("Unexpected commit object ID.")
        return result

    def changes(self, sha: str) -> list[Change]:
        return next(self.iter_changes([sha]))[1]

    def iter_changes(self, shas: Iterable[str], *,
                     batch_size: int = 128) -> Iterator[tuple[str, list[Change]]]:
        """Read non-merge diff stats in bounded batches instead of one process per commit."""
        if not 1 <= batch_size <= 1024:
            raise ValueError("batch_size must be between 1 and 1024.")
        batch: list[str] = []

        def read_batch(ids):
            rows: dict[str, list[Change]] = {sha: [] for sha in ids}
            raw = self.run("diff-tree", "--stdin", "--root", "-r", "--numstat",
                           "-z", "--no-renames", "--no-ext-diff", "--no-textconv",
                           input_data=("\n".join(ids) + "\n").encode("ascii"))
            current = None
            for record in raw.split(b"\0"):
                if not record:
                    continue
                if b"\t" not in record:
                    current = decode(record)
                    if current not in rows:
                        raise GitError("Unexpected Git diff commit ID.")
                elif current is None:
                    raise GitError("Git diff missing commit ID.")
                else:
                    rows[current].append(parse_change(record))
            for sha in ids:
                yield sha, rows[sha]

        for sha in shas:
            if not valid_oid(sha):
                raise GitError("Invalid commit object ID.")
            batch.append(sha)
            if len(batch) == batch_size:
                yield from read_batch(batch)
                batch = []
        if batch:
            yield from read_batch(batch)
