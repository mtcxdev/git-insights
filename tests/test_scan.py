import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from git_insights.github_app import AuthorizedRepository, InstallationToken
from git_insights.reports import ReportOptions
from git_insights.scan import ScanCancelled, ScanError, ScanLimits, scan, supervise
from git_insights.scan_worker import analyze_snapshot, fetch_snapshot


@unittest.skipUnless(sys.platform == "linux" and shutil.which("git"), "Linux scan worker")
class ScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="scan fixture ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")
        self.git("config", "commit.gpgsign", "false")
        (self.source / "code.txt").write_text("one\n")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        self.sha = self.git("rev-parse", "HEAD").decode().strip()
        (self.source / "code.txt").write_text("one\ntwo\n")
        self.git("add", ".")
        self.git("commit", "-qm", "next")
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.limits = ScanLimits(seconds=5, disk_bytes=8 * 1024 * 1024,
                                 report_bytes=1024 * 1024)
        self.repo = AuthorizedRepository(7, 8, "owner/private", True)
        self.token = InstallationToken("fixture-token", time.time() + 3600, 7, 8)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.source), *args],
                                       stderr=subprocess.DEVNULL)

    def request(self):
        return {"repository_id": 8, "full_name": "owner/private", "token": "fixture-token",
                "revision": self.sha, "limits": asdict(self.limits),
                "options": asdict(ReportOptions(command="churn", revision=self.sha))}

    def client(self, token):
        self.assertEqual(token, "fixture-token")
        return SimpleNamespace(repository=lambda owner, name: SimpleNamespace(
            id=8, full_name="owner/private", size_kib=1))

    def local_fetch(self, root, name, revision, token):
        dest = root / "repo.git"
        subprocess.run(["git", "clone", "--quiet", "--bare", str(self.source), str(dest)],
                       check=True, stderr=subprocess.DEVNULL,
                       env={**os.environ, "GIT_ALLOW_PROTOCOL": "file"})
        subprocess.run(["git", "-C", str(dest), "update-ref", "refs/heads/scan", revision],
                       check=True)
        subprocess.run(["git", "-C", str(dest), "symbolic-ref", "HEAD", "refs/heads/scan"],
                       check=True)
        return dest

    def test_exact_snapshot(self):
        with patch.dict(os.environ):
            result = analyze_snapshot(self.scratch, self.request(), fetch=self.local_fetch,
                                      client_factory=self.client)
        self.assertEqual(result["head"], self.sha)
        self.assertEqual(result["result"][0]["added"], 1)
        self.assertFalse((self.scratch / "repo.git" / "code.txt").exists())

    def test_worker_report_parity(self):
        from git_insights.reports import build_report
        from git_insights.repository import Repository
        for command in ("overview", "contributors", "activity", "churn"):
            with self.subTest(command=command):
                scratch = self.scratch / command
                scratch.mkdir()
                request = self.request()
                options = ReportOptions(command=command, revision=self.sha)
                request["options"] = asdict(options)
                expected = build_report(Repository(self.source), options)
                with patch.dict(os.environ):
                    actual = analyze_snapshot(scratch, request, fetch=self.local_fetch,
                                              client_factory=self.client)
                self.assertEqual(actual["result"], expected["result"])
                self.assertEqual(actual["scope"], expected["scope"])
                self.assertEqual(actual["context"]["source"], "github")
                self.assertIsNone(actual["context"]["ref_counts"])

    def test_comprehensive_fetch_once_with_partial_engineering(self):
        from git_insights.github import GitHubError
        from git_insights.comprehensive import valid_comprehensive
        from unittest.mock import Mock
        request = self.request()
        request["options"] = asdict(ReportOptions(command="comprehensive", revision=self.sha))
        client = self.client("fixture-token")
        def unavailable(*args):
            raise GitHubError("permission denied", status=403)
        client.pull_requests = unavailable
        client.issues = unavailable
        client.workflow_runs = unavailable
        fetch = Mock(side_effect=self.local_fetch)
        with patch.dict(os.environ):
            report = analyze_snapshot(self.scratch, request, fetch=fetch, client_factory=lambda token: client)
        fetch.assert_called_once()
        self.assertTrue(valid_comprehensive(report, self.sha, 8))
        self.assertEqual(report["result"]["sections"]["overview"]["metrics"]["commits"], 1)
        self.assertEqual(report["result"]["sections"]["engineering"]["status"], "unavailable")

    def test_identity_mismatch(self):
        wrong = lambda token: SimpleNamespace(repository=lambda *a: SimpleNamespace(
            id=9, full_name="owner/private", size_kib=1))
        with self.assertRaisesRegex(ScanError, "identity changed"):
            analyze_snapshot(self.scratch, self.request(), fetch=self.local_fetch, client_factory=wrong)
        self.assertFalse((self.scratch / "repo.git").exists())

    def test_admission_limit(self):
        large = lambda token: SimpleNamespace(repository=lambda *a: SimpleNamespace(
            id=8, full_name="owner/private", size_kib=999999))
        with self.assertRaisesRegex(ScanError, "admission"):
            analyze_snapshot(self.scratch, self.request(), fetch=self.local_fetch, client_factory=large)

    def test_fetch_arguments(self):
        with patch("git_insights.scan_worker.run_git") as git:
            fetch_snapshot(self.scratch, "owner/private", self.sha, "fixture-token")
        args = git.call_args_list[1].args
        self.assertIn("https://github.com/owner/private.git", args[1])
        self.assertIn(self.sha + ":refs/heads/scan", args[1])
        self.assertIn("--no-recurse-submodules", args[1])
        self.assertNotIn("fixture-token", repr(args[1]))
        self.assertEqual(args[2]["GIT_CONFIG_VALUE_0"], "Authorization: Basic " +
                         base64.b64encode(b"x-access-token:fixture-token").decode())
        self.assertNotIn("GIT_CONFIG_VALUE_0", git.call_args_list[2].args[2])

    def test_scope_mismatch(self):
        other = InstallationToken("fixture-token", time.time() + 3600, 7, 9)
        with self.assertRaisesRegex(ScanError, "scope"):
            scan(self.repo, other, self.sha, ReportOptions(), scratch=self.scratch)

    def test_expiry(self):
        expired = InstallationToken("fixture-token", time.time(), 7, 8)
        with self.assertRaisesRegex(ScanError, "expires"):
            scan(self.repo, expired, self.sha, ReportOptions(), scratch=self.scratch)

    def test_revision_and_scope_validation(self):
        for revision, options in [("main", ReportOptions()), (self.sha, ReportOptions(all_refs=True)),
                                  (self.sha, ReportOptions(command="refs")),
                                  (self.sha, ReportOptions(revision="other"))]:
            with self.subTest(revision=revision, options=options), self.assertRaises(ValueError):
                scan(self.repo, self.token, revision, options, scratch=self.scratch)

    def test_cleanup_after_success(self):
        data = {"schema_version": 1, "command": "overview",
                "scope": {"resolved_revision": self.sha}}
        with patch("git_insights.scan.supervise", return_value=json.dumps(data).encode()) as sup:
            self.assertEqual(scan(self.repo, self.token, self.sha, ReportOptions(),
                                  limits=self.limits, scratch=self.scratch), data)
            command, payload, directory = sup.call_args.args[:3]
            self.assertNotIn("fixture-token", repr(command))
            self.assertIn(b"fixture-token", payload)
            self.assertFalse(directory.exists())
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_cleanup_after_failure(self):
        def fail(command, payload, directory, *args, **kwargs):
            (directory / "private.txt").write_text("private")
            raise ScanError("failure")
        with patch("git_insights.scan.supervise", side_effect=fail), self.assertRaises(ScanError):
            scan(self.repo, self.token, self.sha, ReportOptions(),
                 limits=self.limits, scratch=self.scratch)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_supervisor_success(self):
        result = supervise([sys.executable, "-c", "import sys; print(sys.stdin.read())"],
                           b"fixture", self.scratch, self.limits, lambda: False, env={})
        self.assertEqual(result, b"fixture\n")

    def test_supervisor_cancellation(self):
        start = time.monotonic()
        with self.assertRaises(ScanCancelled):
            supervise([sys.executable, "-c", "import time; time.sleep(30)"], b"",
                      self.scratch, self.limits, lambda: time.monotonic() - start > 0.15, env={})
        self.assertLess(time.monotonic() - start, 5)

    def test_supervisor_timeout(self):
        limits = ScanLimits(seconds=1)
        with self.assertRaisesRegex(ScanError, "time limit"):
            supervise([sys.executable, "-c", "import time; time.sleep(30)"], b"",
                      self.scratch, limits, lambda: False, env={})

    def test_supervisor_disk_budget(self):
        limits = ScanLimits(disk_bytes=4096, report_bytes=1024)
        with self.assertRaisesRegex(ScanError, "disk budget"):
            supervise([sys.executable, "-c", "from pathlib import Path; Path('large').write_bytes(b'x'*8192)"],
                      b"", self.scratch, limits, lambda: False, env={})

    def test_supervisor_report_budget(self):
        limits = ScanLimits(disk_bytes=8192, report_bytes=1024)
        with self.assertRaisesRegex(ScanError, "report size"):
            supervise([sys.executable, "-c", "print('x'*2048)"], b"",
                      self.scratch, limits, lambda: False, env={})


class ScanLimitTests(unittest.TestCase):
    def test_invalid_limits(self):
        for params in ({"seconds": 0}, {"disk_bytes": 1}, {"memory_bytes": -1}, {"cpu_seconds": True}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                ScanLimits(**params)
