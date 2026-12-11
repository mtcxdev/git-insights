import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from git_insights.cli import main
from git_insights.repository import Repository


@unittest.skipUnless(shutil.which("git"), "Git required")
class ReportsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="git insights ")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test User")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args, **extra):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(extra)
        return subprocess.check_output(["git", "-C", str(self.repo), *args], env=env)

    def commit(self, text, stamp="2024-01-02T12:00:00+00:00"):
        (self.repo / "file with spaces.txt").write_text(text, encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "change", GIT_AUTHOR_DATE=stamp,
                 GIT_COMMITTER_DATE=stamp)

    def report(self, command="overview", *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main([command, "--repo", str(self.repo), "--json", *args]), 0)
        return json.loads(out.getvalue())

    def test_empty(self):
        self.assertEqual(self.report()["result"]["commits"], 0)
        self.assertEqual(self.report("churn")["result"], [])

    def test_overview(self):
        self.commit("a\n")
        self.commit("a\nb\n", "2024-02-01T00:00:00+00:00")
        result = self.report()["result"]
        self.assertEqual(result["commits"], 2)
        self.assertEqual(result["contributors"], 1)

    def test_contributors(self):
        self.commit("a\n")
        self.git("config", "user.email", "second@example.com")
        self.commit("b\n")
        self.assertEqual(len(self.report("contributors")["result"]), 2)

    def test_date_filters(self):
        self.commit("a\n")
        self.commit("b\n", "2024-02-01T00:00:00+00:00")
        self.assertEqual(self.report("overview", "--since", "2024-02-01")["result"]["commits"], 1)
        self.assertEqual(self.report("overview", "--until", "2024-01-02")["result"]["commits"], 1)

    def test_activity(self):
        self.commit("a\n")
        self.assertEqual(self.report("activity", "--group", "week")["result"],
                         [{"period": "2024-W01", "commits": 1}])

    def test_churn(self):
        self.commit("a\n")
        self.commit("b\n")
        row = self.report("churn")["result"][0]
        self.assertEqual(row["path"], "file with spaces.txt")
        self.assertEqual((row["added"], row["deleted"], row["commits"]), (2, 1, 2))

    def test_binary(self):
        (self.repo / "image.bin").write_bytes(b"\x00\x01")
        self.git("add", ".")
        self.git("commit", "-qm", "binary")
        self.assertEqual(self.report("churn")["result"][0]["binary_changes"], 1)

    def test_read_only(self):
        self.commit("a\n")
        before = self.git("status", "--porcelain")
        self.report("churn")
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_shallow(self):
        self.commit("a\n")
        self.commit("b\n")
        target = self.repo / "shallow"
        self.git("clone", "--depth=1", self.repo.as_uri(), str(target))
        self.assertTrue(Repository(target).shallow)
        self.assertEqual(len(Repository(target).commits()), 1)

    def test_limit(self):
        self.commit("a\n")
        self.git("config", "user.email", "other@example.com")
        self.commit("b\n")
        self.assertEqual(len(self.report("contributors", "--limit", "1")["result"]), 1)

    def test_partial_clone_rejected(self):
        self.git("config", "remote.origin.promisor", "true")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--repo", str(self.repo)]), 1)


if __name__ == "__main__":
    unittest.main()
