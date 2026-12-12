import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

from git_insights.advanced import branches, engineering, health
from git_insights.github import GitHubError, Issue, PullRequest, WorkflowRun
from git_insights.repository import Commit, Repository
from git_insights.reports import ReportOptions, build_report


@unittest.skipUnless(shutil.which("git"), "Git required")
class AdvancedGitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Alice")
        self.git("config", "user.email", "alice@example.test")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.autocrlf", "false")
        self.commit("common.txt", b"first\n", "2024-01-01T00:00:00+00:00")
        self.first = self.git("rev-parse", "HEAD").decode().strip()
        self.git("tag", "v1")
        self.git("checkout", "-qb", "feature")
        self.commit("feature.txt", b"feature\n", "2024-01-02T00:00:00+00:00")
        self.git("checkout", "-q", "main")
        self.commit("common.txt", b"first\nsecond\n", "2024-02-01T00:00:00+00:00")
        self.git("tag", "-a", "v2", "-m", "release", GIT_COMMITTER_DATE="2024-02-02T00:00:00+00:00")

    def git(self, *args, **extra):
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(extra)
        return subprocess.check_output(["git","-C",str(self.path),*args],env=env)

    def commit(self, name, content, stamp):
        (self.path/name).write_bytes(content)
        self.git("add",".")
        self.git("commit","-qm",name,GIT_AUTHOR_DATE=stamp,GIT_COMMITTER_DATE=stamp)

    def report(self, command, **kwargs):
        return build_report(Repository(self.path), ReportOptions(command=command, **kwargs))["result"]

    def test_hotspots(self):
        rows = self.report("hotspots")
        self.assertEqual(rows[0]["path"],"common.txt")
        self.assertEqual(rows[0]["commits"],2)
        self.assertEqual(rows[0]["churn"],2)

    def test_hotspot_path(self):
        self.assertEqual(self.report("hotspots", paths=("feature.txt",)), [])

    def test_branches(self):
        rows = {r["ref"]:r for r in branches(Repository(self.path),"main",today=date(2024,2,3),stale_days=10)}
        self.assertTrue(rows["refs/heads/feature"]["stale"])
        self.assertEqual(rows["refs/heads/feature"]["ahead"],1)
        self.assertEqual(rows["refs/heads/feature"]["behind"],1)
        self.assertTrue(rows["refs/heads/main"]["merged_into_base"])

    def test_releases(self):
        rows = self.report("releases")
        self.assertEqual([r["tag"] for r in rows],["v1","v2"])
        self.assertFalse(rows[0]["annotated"])
        self.assertTrue(rows[1]["annotated"])
        self.assertEqual(rows[1]["days_since_previous_tag"],32)

    def test_compare(self):
        row = self.report("compare", base="v1")
        self.assertEqual(row["target_only_commits"],1)
        self.assertEqual(row["base_only_commits"],0)
        self.assertTrue(row["target_contains_base"])

    def test_local_engineering_unavailable(self):
        self.assertIsNone(self.report("engineering")["issues"]["metrics"])

    def test_validation(self):
        for kwargs in ({"command":"compare"}, {"command":"branches","author":"x"},
                       {"command":"overview","base":"main"}, {"command":"engineering","paths":("x",)}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ReportOptions(**kwargs)


class MetricsTests(unittest.TestCase):
    def test_concentration(self):
        commits = [Commit(str(i),"x",email,"2024-01-01T00:00:00Z")
                   for i,email in enumerate(("a","a","b","c"))]
        result = health(commits)
        self.assertEqual(result["top_contributor_share"],0.5)
        self.assertEqual(result["contributors_for_half"],1)
        self.assertIsNone(health([])["top_contributor_share"])

    def test_engineering(self):
        class Client:
            def pull_requests(self,*args):
                return [PullRequest(1,1,"closed","2024-01-01T00:00:00Z",None,"2024-01-02T00:00:00Z"),
                        PullRequest(2,2,"open","2024-01-02T00:00:00Z",None,None)]
            def issues(self,*args):
                return [Issue(1,1,"closed","2024-01-01T00:00:00Z","2024-01-01T12:00:00Z")]
            def workflow_runs(self,*args):
                return [WorkflowRun(1,1,"completed","success","2024-01-01T00:00:00Z",
                                    "2024-01-01T02:00:00Z","2024-01-01T01:00:00Z"),
                        WorkflowRun(2,1,"completed","failure","2024-01-01T00:00:00Z",
                                    "2024-01-01T02:00:00Z",None)]
        result = engineering(Client(),"owner","repo")
        self.assertEqual(result["pull_requests"]["metrics"]["median_merge_hours"],24)
        self.assertEqual(result["issues"]["metrics"]["median_close_hours"],12)
        self.assertEqual(result["workflows"]["metrics"]["success_rate"],0.5)
        self.assertEqual(result["workflows"]["metrics"]["median_run_elapsed_hours"],1)
        filtered = engineering(Client(),"owner","repo",since=date(2024,1,2))
        self.assertEqual(filtered["pull_requests"]["metrics"]["total"],1)
        self.assertIsNone(filtered["workflows"]["metrics"]["success_rate"])

    def test_unavailable_and_authentication(self):
        class Client:
            def pull_requests(self,*args):
                raise GitHubError("limited",status=429,retry_after=60)
            def issues(self,*args):
                raise GitHubError("forbidden",status=403)
            def workflow_runs(self,*args):
                return []
        rows = engineering(Client(),"owner","repo")
        self.assertEqual(rows["pull_requests"]["reason"],"rate_limited")
        self.assertIsNone(rows["issues"]["metrics"])
        self.assertEqual(rows["workflows"]["metrics"]["total"],0)
        class Unauthorized(Client):
            def issues(self,*args):
                raise GitHubError("unauthorized",status=401)
        with self.assertRaises(GitHubError):
            engineering(Unauthorized(),"owner","repo")

    def test_duplicate_pages_rejected(self):
        class Client:
            def pull_requests(self,*args):
                item = PullRequest(1,1,"open","2024-01-01T00:00:00Z",None,None)
                return [item,item]
            def issues(self,*args): return []
            def workflow_runs(self,*args): return []
        self.assertFalse(engineering(Client(),"owner","repo")["pull_requests"]["available"])
