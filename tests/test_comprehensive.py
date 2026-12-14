import unittest
from unittest.mock import Mock
from git_insights.repository import Commit, Change, GitError
from git_insights.reports import ReportOptions, build_report
from git_insights.comprehensive import valid_comprehensive

SHA = "a" * 40


class ComprehensiveTests(unittest.TestCase):
    def fixture(self):
        repo = Mock(head=SHA, shallow=False)
        repo.resolve.return_value = SHA
        repo.run.return_value = b""
        repo.commits.return_value = [Commit(SHA, "Alice", "private@example.test", "2026-01-01T00:00:00+00:00")]
        repo.tree_stats.return_value = {"tracked_files": 1, "symlinks": 0, "submodules": 0}
        repo.iter_changes.side_effect = lambda shas: iter([(SHA, [Change("src/main.py", 5, 1)])])
        return repo

    def report(self, repo, **options):
        return build_report(repo, ReportOptions(command="comprehensive", revision=SHA, **options),
                            remote_metadata={"repository_id": 8})

    def test_single_history_and_diff_traversal(self):
        repo = self.fixture()
        report = self.report(repo)
        self.assertTrue(valid_comprehensive(report, SHA, 8))
        repo.commits.assert_called_once()
        repo.iter_changes.assert_called_once()
        sections = report["result"]["sections"]
        self.assertEqual(sections["overview"]["metrics"]["commits"], 1)
        self.assertEqual(sections["churn"]["metrics"]["rows"][0]["added"], 5)
        self.assertEqual(sections["hotspots"]["metrics"]["rows"][0]["churn"], 6)
        self.assertNotIn("private@example.test", repr(report))
        self.assertEqual(sections["engineering"]["status"], "unavailable")
        self.assertEqual(report["result"]["coverage"]["status"], "partial")

    def test_partial_diff_preserves_other_evidence(self):
        repo = self.fixture()
        repo.iter_changes.side_effect = GitError("fixture")
        report = self.report(repo)
        self.assertTrue(valid_comprehensive(report, SHA, 8))
        self.assertIsNone(report["result"]["sections"]["churn"]["metrics"])
        self.assertEqual(report["result"]["sections"]["overview"]["metrics"]["commits"], 1)

    def test_row_limit_and_validation(self):
        repo = self.fixture()
        repo.iter_changes.side_effect = lambda shas: iter([(SHA, [Change(str(i), 1, 0) for i in range(125)])])
        report = self.report(repo)
        section = report["result"]["sections"]["churn"]
        self.assertEqual(section["status"], "partial")
        self.assertEqual(section["metrics"]["total_rows"], 125)
        self.assertEqual(len(section["metrics"]["rows"]), 100)
        self.assertFalse(valid_comprehensive(report, SHA, 9))
        section["metrics"]["returned_rows"] = 5
        self.assertFalse(valid_comprehensive(report, SHA, 8))

    def test_scope_and_legacy(self):
        for opts in ({"paths": ("src",)}, {"author": "Alice"}, {"all_refs": True}):
            with self.assertRaises(ValueError):
                ReportOptions(command="comprehensive", **opts)
        report = build_report(self.fixture(), ReportOptions(revision=SHA), remote_metadata={})
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["result"]["commits"], 1)
