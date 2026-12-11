from datetime import datetime, timezone
import unittest

from git_insights.analytics import author_datetime, activity, overview, select
from git_insights.repository import Commit


class DateTests(unittest.TestCase):
    def test_utc_suffix(self):
        self.assertEqual(author_datetime("2024-01-02T12:00:00Z"),
                         datetime(2024, 1, 2, 12, tzinfo=timezone.utc))

    def test_positive_offset(self):
        self.assertEqual(author_datetime("2024-01-02T00:30:00+01:00").isoformat(),
                         "2024-01-01T23:30:00+00:00")

    def test_negative_offset(self):
        self.assertEqual(author_datetime("2024-01-01T23:30:00-02:00").isoformat(),
                         "2024-01-02T01:30:00+00:00")

    def test_timezone_required(self):
        with self.assertRaises(ValueError):
            author_datetime("2024-01-01T00:00:00")

    def test_all_reports_use_utc(self):
        commits = [Commit("a", "A", "a@example.test", "2024-01-02T00:30:00+01:00"),
                   Commit("b", "B", "b@example.test", "2024-01-01T12:00:00Z")]
        self.assertEqual(len(select(commits, datetime(2024, 1, 1).date(),
                                    datetime(2024, 1, 1).date())), 2)
        self.assertEqual(activity(commits, "day"), [{"period": "2024-01-01", "commits": 2}])
        self.assertEqual(overview(commits)["last_commit"], "2024-01-01T23:30:00+00:00")
