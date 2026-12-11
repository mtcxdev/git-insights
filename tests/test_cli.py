import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from git_insights.cli import main, print_terminal
from git_insights.reports import ReportOptions, build_report, normalize_path
from git_insights.repository import Repository


@unittest.skipUnless(shutil.which("git"), "Git required")
class CLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="git cli ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Alice")
        self.git("config", "user.email", "alice@example.test")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        (self.root / "src").mkdir()
        (self.root / "src" / "one.txt").write_bytes(b"one\n")
        (self.root / "README.md").write_bytes(b"readme\n")
        self.git("add", ".")
        self.git("commit", "-qm", "first")
        self.first = self.git("rev-parse", "HEAD").decode().strip()
        self.git("tag", "v1")
        self.git("checkout", "-qb", "feature")
        self.git("config", "user.name", "Bob")
        self.git("config", "user.email", "bob@example.test")
        (self.root / "src" / "two.txt").write_bytes(b"two\n")
        self.git("add", ".")
        self.git("commit", "-qm", "second")
        self.git("checkout", "-q", "main")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        return subprocess.check_output(["git", "-C", str(self.root), *args], env=env)

    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = main([*args, "--repo", str(self.root)])
        return status, out.getvalue(), err.getvalue()

    def report(self, *args):
        status, out, err = self.invoke(*args, "--format", "json")
        self.assertEqual(status, 0, err)
        return json.loads(out)

    def test_default_head(self):
        report = self.report()
        self.assertEqual(report["result"]["commits"], 1)
        self.assertEqual(report["scope"]["resolved_revision"], self.first)

    def test_revision_and_alias(self):
        self.assertEqual(self.report("overview", "--branch", "feature")["result"]["commits"], 2)
        self.assertEqual(self.report("overview", "--revision", "v1")["result"]["commits"], 1)

    def test_all_and_author(self):
        report = self.report("contributors", "--all", "--author", "BOB")
        self.assertEqual(report["result"][0]["email"], "bob@example.test")
        self.assertTrue(report["scope"]["all_refs"])
        self.assertIsNone(report["scope"]["resolved_revision"])

    def test_churn_path_only(self):
        report = self.report("churn", "--all", "--path", "src/")
        self.assertEqual({r["path"] for r in report["result"]}, {"src/one.txt", "src/two.txt"})
        self.assertEqual(report["scope"]["paths"], ["src"])

    def test_repeat_paths(self):
        result = self.report("churn", "--all", "--path", "src/two.txt", "--path", "README.md")
        self.assertEqual({r["path"] for r in result["result"]}, {"src/two.txt", "README.md"})

    def test_refs(self):
        result = self.report("refs")["result"]
        self.assertEqual({r["name"] for r in result}, {"refs/heads/main", "refs/heads/feature", "refs/tags/v1"})

    def test_format_alias_and_shared_report(self):
        status, out, err = self.invoke("overview", "--json")
        self.assertEqual(status, 0, err)
        self.assertEqual(json.loads(out), build_report(Repository(self.root), ReportOptions()))

    def test_terminal_table(self):
        status, out, err = self.invoke("contributors", "--all")
        self.assertEqual(status, 0, err)
        self.assertIn("Commits", out)
        self.assertIn("alice@example.test", out)
        self.assertNotIn("\x1b", out)

    def test_argument_errors(self):
        for args in [("--all", "--revision", "main"), ("--json", "--format", "terminal"),
                     ("--path", "../outside"), ("refs", "--author", "Alice"),
                     ("overview", "--group", "day"), ("--since", "2025-01-01", "--until", "2024-01-01")]:
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as e:
                    main([*args, "--repo", str(self.root)])
                self.assertEqual(e.exception.code, 2)

    def test_invalid_revision(self):
        status, out, err = self.invoke("--revision", "nonexistent")
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("git-insights:", err)

    def test_terminal_escapes_controls(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            print_terminal({"shallow": False, "command": "churn",
                            "result": [{"path": "x\x1b[31m\nz", "commits": 1}]})
        self.assertNotIn("\x1b", out.getvalue())
        self.assertIn(r"\x1b", out.getvalue())


class PathTests(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(normalize_path("./src//one.txt"), "src/one.txt")
        self.assertEqual(normalize_path("."), ".")
        for path in ("", "/tmp", "../x", "src/../x", "C:/tmp", "x\0"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                normalize_path(path)
