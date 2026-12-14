import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from git_insights.repository import Repository, GitError
from git_insights.static_inspection import collect_static, parse_manifest, read_tree


class StaticInspectionTests(unittest.TestCase):
    def test_manifest_redaction(self):
        rows, parsed = parse_manifest("package.json", json.dumps({"dependencies": {
            "react": "^19.0.0", "private-lib": "https://user:secret@example.test/pkg",
            "fixed": "1.2.3"}, "scripts": {"build": "touch SHOULD_NOT_EXIST"}}))
        self.assertTrue(parsed)
        self.assertEqual(rows[0]["name"], "react")
        self.assertIsNone(rows[0]["exact_declared_version"])
        self.assertEqual(rows[2]["exact_declared_version"], "1.2.3")
        self.assertNotIn("secret", repr(rows))
        self.assertNotIn("SHOULD_NOT_EXIST", repr(rows))

    def test_tree_skips_unsafe_paths_and_symlinks(self):
        oid = b"a" * 40
        repo = Mock()
        repo.run.return_value = (b"100644 blob " + oid + b" 5\tsrc/main.py\0"
                                 + b"120000 blob " + oid + b" 5\tlink\0"
                                 + b"100644 blob " + oid + b" 5\t../outside\0"
                                 + b"100644 blob " + oid + b" 5\tbad\npath\0"
                                 + b"160000 commit " + oid + b" -\tmodule\0")
        entries, total, skipped = read_tree(repo, "a" * 40)
        self.assertEqual(entries, [("src/main.py", "a" * 40, 5)])
        self.assertEqual((total, skipped), (5, 4))

    def test_tree_failure_does_not_claim_clean_repository(self):
        repo = Mock()
        repo.run.side_effect = GitError("fixture")
        sections = collect_static(repo, "a" * 40)
        self.assertTrue(all(s[0] == "unavailable" for s in sections.values()))

    @unittest.skipUnless(shutil.which("git"), "Git required")
    def test_committed_snapshot_only_and_bounded_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return subprocess.check_output(["git", "-C", tmp, *args], stderr=subprocess.DEVNULL)
            git("init", "-q")
            git("config", "user.name", "Fixture")
            git("config", "user.email", "fixture@example.test")
            git("config", "commit.gpgsign", "false")
            for path, text in {
                "package.json": '{"dependencies":{"react":"^19.0.0"},"scripts":{"postinstall":"touch SHOULD_NOT_EXIST"}}',
                "src/main.py": 'api_key = "fixture-secret-value-never-retain"\n',
                "src/large.py": "x = 1\n" * 20000,
                "src/binary.py": "binary\0payload",
                "tests/test_app.py": "assert True\n",
                "README.md": "# Project\n",
                ".github/workflows/ci.yml": "name: CI\n",
                "Dockerfile": "FROM scratch\n",
                ".env": "SECRET=do-not-read\n",
                "package-lock.json": "{}",
            }.items():
                p = root / path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
            git("add", ".")
            git("commit", "-qm", "fixture")
            snapshot = git("rev-parse", "HEAD").decode().strip()
            (root / "package.json").write_text('{"dependencies":{"vue":"3.0.0"}}')
            result = collect_static(Repository(root), snapshot)
            self.assertIn("React", result["technology"][2]["framework_signals"])
            self.assertNotIn("Vue", result["technology"][2]["framework_signals"])
            self.assertEqual(result["testing"][2]["test_execution"], "not_run")
            self.assertEqual(result["infrastructure"][2]["workflow_files"], 1)
            self.assertEqual(result["security"][2]["potential_credential_files"], 1)
            self.assertTrue(result["security"][2]["findings"])
            self.assertNotIn("fixture-secret-value-never-retain", repr(result))
            self.assertNotIn("do-not-read", repr(result))
            self.assertGreaterEqual(result["code_quality"][2]["skipped_blob_candidates"], 2)
            self.assertFalse((root / "SHOULD_NOT_EXIST").exists())


    def test_key_marker_without_key_body_is_not_a_finding(self):
        from git_insights.static_inspection import SECRET_PATTERNS
        pem = dict(SECRET_PATTERNS)["private_key_block"]
        self.assertIsNone(pem.search('if "-----BEGIN PRIVATE KEY-----" in value: pass'))
        self.assertIsNotNone(pem.search("-----BEGIN PRIVATE KEY-----\n"+"A"*64+"\n"+"B"*64+"\n-----END PRIVATE KEY-----"))
