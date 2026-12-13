import sqlite3
from contextlib import closing
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from git_insights.control import CapacityError, ControlError, ControlPlane
from git_insights.github_app import AuthorizedRepository, Identity, OAuthAttempt, UserTokens
from git_insights.reports import ReportOptions
from git_insights.sessions import SessionStore

SHA = "a" * 40


class ControlTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "control.sqlite"
        self.now = 1000
        self.cp = ControlPlane(self.path,clock=lambda:self.now)
        for uid in (1,2,3):
            self.cp.register_identity(Identity(uid,f"user{uid}"))
        self.workspace = self.cp.create_workspace(1,"Team")
        self.other = self.cp.create_workspace(3,"Other")
        self.cp.add_member(1,self.workspace,2,"member")
        self.access = {(1,7,8),(2,7,8),(3,7,8)}
        self.cp.connect_repository(1,self.workspace,7,8,self.authorize)

    def authorize(self, actor, installation, repository):
        if (actor,installation,repository) not in self.access:
            raise ControlError("Access denied.")
        return AuthorizedRepository(installation,repository,"owner/private",True)

    def enqueue(self, actor=1):
        return self.cp.enqueue(actor,self.workspace,8,SHA,ReportOptions(),self.authorize)

    def report(self):
        return {"schema_version":1,"command":"overview","scope":{"resolved_revision":SHA},
                "result":{"commits":1}}

    def test_workspace_scope(self):
        self.assertEqual([w["id"] for w in self.cp.workspaces(2)],[self.workspace])
        with self.assertRaises(ControlError):
            self.cp.repositories(3,self.workspace,self.authorize)

    def test_cross_workspace_job(self):
        job = self.enqueue()
        with self.assertRaises(ControlError):
            self.cp.get_job(3,self.other,job,self.authorize)
        with self.assertRaises(ControlError):
            self.cp.get_job(3,self.workspace,job,self.authorize)

    def test_viewer_cannot_enqueue(self):
        self.cp.add_member(1,self.workspace,2,"viewer")
        with self.assertRaises(ControlError):
            self.enqueue(2)

    def test_only_owner_manages_members(self):
        with self.assertRaises(ControlError):
            self.cp.add_member(2,self.workspace,3,"member")
        with self.assertRaises(ControlError):
            self.cp.remove_member(1,self.workspace,1)

    def test_repository_revocation(self):
        job = self.enqueue()
        self.access.remove((2,7,8))
        with self.assertRaises(ControlError):
            self.cp.get_job(2,self.workspace,job,self.authorize)
        with self.assertRaises(ControlError):
            self.cp.repositories(2,self.workspace,self.authorize)

    def test_queue_capacity_and_existing_dedup(self):
        first = self.enqueue()
        for i in range(1,30):
            self.cp.enqueue(1,self.workspace,8,f"{i:040x}",ReportOptions(),self.authorize)
        self.assertEqual(self.enqueue(),first)
        with self.assertRaises(CapacityError):
            self.cp.enqueue(1,self.workspace,8,"f"*40,ReportOptions(),self.authorize)

    def test_same_repository_concurrency(self):
        self.enqueue()
        self.cp.enqueue(1,self.workspace,8,"b"*40,ReportOptions(),self.authorize)
        first = self.cp.claim()
        self.assertIsNone(self.cp.claim())
        self.cp.finish(first["id"],first["lease"],error_code="scan_failed")
        self.assertIsNotNone(self.cp.claim())

    def test_request_budget(self):
        self.assertTrue(self.cp.consume_request(1,limit=2))
        self.assertTrue(self.cp.consume_request(1,limit=2))
        self.assertFalse(self.cp.consume_request(1,limit=2))
        self.assertTrue(self.cp.consume_request(2,limit=2))
        self.now+=60
        self.assertTrue(self.cp.consume_request(1,limit=2))

    def test_terminal_report_retention(self):
        job=self.enqueue()
        claim=self.cp.claim()
        self.cp.finish(job,claim["lease"],report=self.report())
        self.now+=31*86400
        self.assertEqual(self.cp.maintain(),1)
        with self.assertRaises(ControlError):
            self.cp.get_report(1,self.workspace,job,self.authorize)

    def test_claim_once(self):
        self.enqueue()
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _:self.cp.claim(),range(2)))
        self.assertEqual(sum(c is not None for c in claims),1)

    def test_job_completion_and_report_access(self):
        job = self.enqueue()
        claim = self.cp.claim()
        with self.assertRaises(ControlError):
            self.cp.finish(job,"wrong",report=self.report())
        self.cp.finish(job,claim["lease"],report=self.report())
        self.assertEqual(self.cp.get_report(2,self.workspace,job,self.authorize),self.report())
        self.access.remove((2,7,8))
        with self.assertRaises(ControlError):
            self.cp.get_report(2,self.workspace,job,self.authorize)

    def test_invalid_report(self):
        job = self.enqueue()
        claim = self.cp.claim()
        report = self.report()
        report["scope"]["resolved_revision"] = "b"*40
        with self.assertRaises(ControlError):
            self.cp.finish(job,claim["lease"],report=report)
        self.assertTrue(self.cp.lease_active(job,claim["lease"]))

    def test_cancel_invalidates_lease(self):
        job = self.enqueue(2)
        claim = self.cp.claim()
        self.cp.cancel(1,self.workspace,job,self.authorize)
        self.assertFalse(self.cp.lease_active(job,claim["lease"]))
        with self.assertRaises(ControlError):
            self.cp.finish(job,claim["lease"],report=self.report())

    def test_remove_member_cancels(self):
        job = self.enqueue(2)
        claim = self.cp.claim()
        self.cp.remove_member(1,self.workspace,2)
        self.assertFalse(self.cp.lease_active(job,claim["lease"]))

    def test_expired_lease(self):
        job = self.enqueue()
        claim = self.cp.claim(lease_seconds=1)
        self.now += 2
        self.assertFalse(self.cp.lease_active(job,claim["lease"]))
        self.assertIsNone(self.cp.claim())
        self.assertEqual(self.cp.get_job(1,self.workspace,job,self.authorize)["error_code"],"lease_expired")

    def test_disconnect_cascades(self):
        job = self.enqueue()
        claim = self.cp.claim()
        self.cp.finish(job,claim["lease"],report=self.report())
        self.cp.disconnect(1,self.workspace,8)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reports").fetchone()[0],0)

    def test_invalidation_removes_jobs(self):
        job = self.enqueue()
        claim = self.cp.claim()
        self.cp.invalidate(7,(8,))
        self.assertFalse(self.cp.lease_active(job,claim["lease"]))

    def test_persistence(self):
        job = self.enqueue()
        cp = ControlPlane(self.path)
        self.assertEqual(cp.get_job(1,self.workspace,job,self.authorize)["status"],"queued")

    def test_invalid_revision(self):
        with self.assertRaises(ValueError):
            self.cp.enqueue(1,self.workspace,8,"main",ReportOptions(),self.authorize)


class SessionTests(unittest.TestCase):
    def setUp(self):
        try:
            from cryptography.fernet import Fernet
        except ImportError:
            self.skipTest("Optional server crypto dependency not installed")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"sessions.sqlite"
        self.now = 1000
        self.key = Fernet.generate_key()
        self.store = SessionStore(self.path,self.key,clock=lambda:self.now)
        self.tokens = UserTokens("private-access","private-refresh",2000,3000)

    def test_state_binding_and_single_use(self):
        attempt = OAuthAttempt("state","verifier","browser",1100)
        self.store.save(attempt)
        self.assertIsNone(self.store.consume("state","other",1000))
        self.assertEqual(self.store.consume("state","browser",1000),attempt)
        self.assertIsNone(self.store.consume("state","browser",1000))

    def test_state_expiry(self):
        self.store.save(OAuthAttempt("state","verifier","browser",1001))
        self.assertIsNone(self.store.consume("state","browser",1002))

    def test_encrypted_session_and_revocation(self):
        sid = self.store.create(Identity(1,"user"),self.tokens)
        self.assertEqual(self.store.read(sid),(1,self.tokens))
        raw = self.path.read_bytes()
        self.assertNotIn(b"private-access",raw)
        self.assertNotIn(sid.encode(),raw)
        self.store.revoke(sid)
        self.assertIsNone(self.store.read(sid))

    def test_rotation_cas(self):
        sid = self.store.create(Identity(1,"user"),self.tokens)
        new = UserTokens("new-access","new-refresh",2500,4000)
        self.assertTrue(self.store.replace_tokens(sid,"private-refresh",new))
        self.assertFalse(self.store.replace_tokens(sid,"private-refresh",self.tokens))
        self.assertEqual(self.store.read(sid),(1,new))

    def test_revoke_user(self):
        sid = self.store.create(Identity(1,"user"),self.tokens)
        self.store.revoke_user(1)
        self.assertIsNone(self.store.read(sid))

    def test_session_expiry(self):
        sid = self.store.create(Identity(1,"user"),self.tokens,ttl=10)
        self.now += 11
        self.assertIsNone(self.store.read(sid))
