import csv
import io
import json
import unittest

from git_insights.exports import export_report


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.report = {"schema_version":1,"command":"churn","scope":{"resolved_revision":"abc"},
                       "result":[{"path":" =HYPERLINK(\"https://evil.test\")","added":1},
                                 {"path":"<script>alert(1)</script>|![x](https://evil.test)","added":-2}]}

    def test_json_roundtrip(self):
        self.assertEqual(json.loads(export_report(self.report,"json")),self.report)

    def test_csv_formula_protection(self):
        rows=list(csv.reader(io.StringIO(export_report(self.report,"csv"))))
        self.assertTrue(rows[1][0].startswith("'"))
        self.assertEqual(rows[2][1],"-2")

    def test_markdown_escapes_markup(self):
        result=export_report(self.report,"markdown")
        self.assertNotIn("<script>",result)
        self.assertNotIn("![x]",result)
        self.assertIn("&#124;",result)

    def test_html_passive(self):
        result=export_report(self.report,"html")
        self.assertNotIn("<script>",result)
        self.assertIn("&lt;script&gt;",result)
        self.assertIn("default-src 'none'",result)

    def test_unavailable_metric(self):
        result=export_report({"result":{"count":None}},"csv")
        self.assertIn("Unavailable",result)

    def test_empty(self):
        self.assertEqual(export_report({"result":[]},"csv"),"")
        self.assertIn("No matching results",export_report({"result":[]},"html"))

    def test_invalid_format(self):
        with self.assertRaises(ValueError):
            export_report(self.report,"pdf")

    def test_comprehensive_sections_are_readable(self):
        report = {"schema_version":2,"command":"comprehensive","scope":{"resolved_revision":"abc"},
                  "result":{"sections":{"overview":{"status":"complete","metrics":{"commits":7,"contributors":1}},
                  "security":{"status":"partial","metrics":{"findings":[{"path":"<script>|bad","kind":"heuristic"}]}}},
                  "coverage":{"status":"partial","not_collected":["advisories"]}}}
        md = export_report(report, "markdown")
        self.assertIn("## Executive summary", md)
        self.assertIn("## Security", md)
        self.assertNotIn("<script>", md)
        self.assertIn("&#124;", md)
        self.assertIn("## Analysis limitations", md)
        self.assertNotIn("<script>", export_report(report, "html"))
        with self.assertRaises(ValueError):
            export_report(report, "csv")
