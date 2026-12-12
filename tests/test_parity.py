"""Shared snapshot report contracts on actual Git repositories."""
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

from git_insights.analytics import contributors
from git_insights.repository import Commit, Repository
from git_insights.reports import ReportOptions, build_report


@unittest.skipUnless(shutil.which("git"), "Git required")
class ParityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="analytics parity ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Alice")
        self.git("config", "user.email", "alice@example.test")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        (self.source / "src").mkdir()
        (self.source / "src" / "one.txt").write_bytes(b"a\n")
        (self.source / "README.md").write_bytes(b"readme\n")
        self.commit("first", "2024-01-01T00:00:00+00:00")
        self.first = self.git("rev-parse", "HEAD").decode().strip()
        self.git("tag", "v1")
        self.git("config", "user.name", "Bob")
        self.git("config", "user.email", "bob@example.test")
        (self.source / "src" / "one.txt").write_bytes(b"a\nb\n")
        (self.source / "binary.bin").write_bytes(b"\0\1")
        self.commit("second", "2024-02-01T00:00:00+00:00")
        self.sha = self.git("rev-parse", "HEAD").decode().strip()
        self.bare = self.root / "snapshot.git"
        self.git("clone", "--quiet", "--bare", str(self.source), str(self.bare))
        (self.source / "untracked.txt").write_bytes(b"not committed")
        (self.source / "src" / "one.txt").write_bytes(b"dirty worktree")

    def git(self, *args, **extra):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(extra)
        return subprocess.check_output(["git", "-C", str(self.source), *args], env=env)

    def commit(self, message, stamp):
        self.git("add", ".")
        self.git("commit", "-qm", message, GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)

    def reports(self, options):
        local = build_report(Repository(self.source), options)
        remote = build_report(Repository(self.bare, isolated=True), options,
                              remote_metadata={"repository_id": 8, "full_name": "owner/repo"})
        return local, remote

    def test_core_report_parity(self):
        for command in ("overview", "contributors", "activity", "churn"):
            for filters in ({}, {"paths": ("src",)}, {"author": "Bob"},
                            {"since": date(2024, 2, 1)}, {"limit": 1}):
                with self.subTest(command=command, filters=filters):
                    local, remote = self.reports(ReportOptions(command=command, revision=self.sha, **filters))
                    self.assertEqual(local["result"], remote["result"])
                    self.assertEqual(local["scope"], remote["scope"])

    def test_tree_counts_ignore_dirty_files(self):
        local, _ = self.reports(ReportOptions(revision=self.sha))
        self.assertEqual(local["result"]["tracked_files"], 3)
        self.assertEqual(local["result"]["submodules"], 0)
        self.assertEqual(local["result"]["active_days"], 2)
        self.assertEqual(local["result"]["history_span_days"], 31)

    def test_tree_counts_at_old_revision(self):
        local, remote = self.reports(ReportOptions(revision=self.first))
        self.assertEqual(local["result"]["tracked_files"], 2)
        self.assertEqual(local["result"], remote["result"])

    def test_tree_path_scope(self):
        local, _ = self.reports(ReportOptions(revision=self.sha, paths=("src",)))
        self.assertEqual(local["result"]["tracked_files"], 1)
        root, _ = self.reports(ReportOptions(revision=self.sha, paths=(".",)))
        self.assertEqual(root["result"]["tracked_files"], 3)

    def test_all_refs_tree_unavailable(self):
        report = build_report(Repository(self.source), ReportOptions(all_refs=True))
        self.assertIsNone(report["result"]["tracked_files"])

    def test_context_availability(self):
        local, remote = self.reports(ReportOptions(revision=self.sha))
        self.assertIsNone(local["context"]["github_metadata"])
        self.assertEqual(local["context"]["ref_counts"]["tags"], 1)
        self.assertIsNone(remote["context"]["ref_counts"])
        self.assertEqual(remote["context"]["github_metadata"]["repository_id"], 8)

    def test_filtered_history_does_not_change_snapshot(self):
        local, _ = self.reports(ReportOptions(revision=self.sha, author="nobody"))
        self.assertEqual(local["result"]["commits"], 0)
        self.assertEqual(local["result"]["tracked_files"], 3)
        self.assertIsNone(local["result"]["history_span_days"])


class ContributorTests(unittest.TestCase):
    def test_identity_order_independent(self):
        old = Commit("a", "Old name", "ALICE@example.test", "2024-01-01T00:00:00Z")
        new = Commit("b", "New name", "alice@example.test", "2024-02-01T00:00:00Z")
        self.assertEqual(contributors([old, new]), contributors([new, old]))
        self.assertEqual(contributors([old, new])[0]["name"], "New name")
