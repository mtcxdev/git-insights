import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from git_insights.repository import GitError, Repository


@unittest.skipUnless(shutil.which("git"), "Git required")
class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="git engine ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "repo"
        self.path.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        return subprocess.check_output(["git", "-C", str(self.path), *args], env=env)

    def commit(self, name, content):
        (self.path / name).write_bytes(content)
        self.git("add", ".")
        self.git("commit", "-qm", name)
        return self.git("rev-parse", "HEAD").decode().strip()

    def test_revision_and_paths(self):
        first = self.commit("one.txt", b"a\n")
        second = self.commit("two.txt", b"b\n")
        repo = Repository(self.path)
        self.assertEqual(repo.resolve("HEAD~1"), first)
        self.assertEqual([c.sha for c in repo.commits("HEAD~1")], [first])
        self.assertEqual([c.sha for c in repo.commits(paths=["two.txt"])], [second])
        self.assertEqual(repo.commits(paths=["*.txt"]), [])
        with self.assertRaises(GitError):
            repo.resolve("--help")
        with self.assertRaises(GitError):
            repo.resolve("missing")

    def test_refs_and_all_history(self):
        first = self.commit("one.txt", b"a\n")
        self.git("tag", "-a", "v1", "-m", "release")
        self.git("branch", "other")
        self.git("checkout", "-q", "other")
        other = self.commit("other.txt", b"b\n")
        self.git("checkout", "-q", "main")
        main = self.commit("main.txt", b"c\n")
        repo = Repository(self.path)
        refs = {r.name: r for r in repo.refs()}
        self.assertEqual(refs["refs/heads/other"].sha, other)
        self.assertEqual(refs["refs/tags/v1"].peeled_sha, first)
        self.assertEqual({c.sha for c in repo.commits(all_refs=True)}, {first, other, main})
        with self.assertRaises(GitError):
            repo.commits("main", all_refs=True)

    def test_bare_and_worktree(self):
        first = self.commit("one.txt", b"a\n")
        bare = self.root / "bare.git"
        self.git("clone", "-q", "--bare", str(self.path), str(bare))
        worktree = self.root / "worktree"
        self.git("worktree", "add", "-q", "--detach", str(worktree), first)
        self.assertTrue(Repository(bare).bare)
        self.assertEqual(Repository(bare).commits()[0].sha, first)
        self.assertEqual(Repository(worktree).commits()[0].sha, first)
        nested = self.path / "nested"
        nested.mkdir()
        self.assertEqual(Repository(nested).path.resolve(), self.path.resolve())

    def test_batched_changes(self):
        a = self.commit("one.txt", b"a\n")
        b = self.commit("one.txt", b"a\nb\n")
        c = self.commit("binary.bin", b"\x00\x01")
        self.git("commit", "--allow-empty", "-qm", "empty")
        empty = self.git("rev-parse", "HEAD").decode().strip()
        repo = Repository(self.path)
        rows = dict(repo.iter_changes([a, b, c, empty], batch_size=2))
        self.assertEqual(rows[a][0].added, 1)
        self.assertEqual(rows[b][0].added, 1)
        self.assertIsNone(rows[c][0].added)
        self.assertEqual(rows[empty], [])
        self.assertEqual(repo.changes(a), rows[a])
        with self.assertRaises(GitError):
            list(repo.iter_changes(["--help"]))

    def test_merge_not_counted_as_diff(self):
        self.commit("one.txt", b"a\n")
        self.git("checkout", "-qb", "feature")
        self.commit("two.txt", b"b\n")
        self.git("checkout", "-q", "main")
        self.commit("three.txt", b"c\n")
        self.git("merge", "--no-ff", "-qm", "merge", "feature")
        repo = Repository(self.path)
        self.assertEqual(len(repo.commits()), 4)
        self.assertEqual(repo.changes(repo.head), [])

    def test_shallow_and_empty(self):
        self.assertEqual(Repository(self.path).commits(), [])
        self.assertEqual(Repository(self.path).commits(all_refs=True), [])
        self.commit("one.txt", b"a\n")
        self.commit("one.txt", b"b\n")
        shallow = self.root / "shallow"
        self.git("clone", "-q", "--depth=1", self.path.as_uri(), str(shallow))
        repo = Repository(shallow)
        self.assertTrue(repo.shallow)
        self.assertEqual(len(repo.commits()), 1)

    def test_output_bound(self):
        self.commit("one.txt", b"a\n")
        repo = Repository(self.path)
        repo.output_limit = 8
        with self.assertRaisesRegex(GitError, "output limit"):
            repo.run("rev-parse", "HEAD")

    def test_unusual_path(self):
        if os.name == "nt":
            self.skipTest("Windows does not support control characters in filenames")
        sha = self.commit("tab\tline\n.txt", b"a\n")
        self.assertEqual(Repository(self.path).changes(sha)[0].path, "tab\tline\n.txt")
