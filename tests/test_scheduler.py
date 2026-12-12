import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path

from git_insights.control import ControlPlane, ControlError
from git_insights.github_app import AuthorizedRepository, Identity
from git_insights.github import GitHubError
from git_insights.reports import ReportOptions
from git_insights.scheduler import Scheduler

SHA = "a"*40


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now=1000
        self.cp=ControlPlane(Path(tmp.name)/"data.db",clock=lambda:self.now)
        self.cp.register_identity(Identity(1,"owner"))
        self.cp.register_identity(Identity(2,"member"))
        self.workspace=self.cp.create_workspace(1,"Team")
        self.cp.add_member(1,self.workspace,2,"member")
        self.cp.connect_repository(1,self.workspace,7,8,self.authorize)
        self.scheduler=Scheduler(self.cp)

    def authorize(self, actor, installation, repository):
        return AuthorizedRepository(installation,repository,"owner/repo",True)

    def resolve(self, actor, repo):
        return SHA

    def schedule(self, **kwargs):
        return self.scheduler.create(1,self.workspace,8,ReportOptions(),
                                     self.authorize,interval_seconds=900,**kwargs)

    def tick(self):
        return self.scheduler.tick(self.authorize,self.resolve)

    def enqueue(self):
        return self.cp.enqueue(1,self.workspace,8,SHA,ReportOptions(),self.authorize)

    def finish(self):
        claim=self.cp.claim()
        self.cp.finish(claim["id"],claim["lease"],report={"schema_version":1,
                       "command":"overview","scope":{"resolved_revision":SHA},"result":{"commits":1}})
        return claim["id"]

    def deliver(self, obj, event, delivery="12345678-abcd-abcd-abcd-123456789abc"):
        body=json.dumps(obj).encode()
        headers={"X-GitHub-Delivery":delivery,"X-GitHub-Event":event,
                 "X-Hub-Signature-256":"sha256="+hmac.new(b"secret",body,hashlib.sha256).hexdigest()}
        return self.scheduler.webhook(body,headers,b"secret")

    def test_manual_dedup(self):
        self.assertEqual(self.enqueue(),self.enqueue())
        self.assertIsNotNone(self.cp.claim())
        self.assertIsNone(self.cp.claim())

    def test_periodic_reuse(self):
        self.schedule()
        first=self.tick()[0]
        self.assertEqual(self.finish(),first)
        self.now+=900
        self.assertEqual(self.tick(),[first])
        self.assertIsNone(self.cp.claim())

    def test_new_revision_new_job(self):
        self.schedule()
        old=self.tick()[0]
        self.finish()
        self.now+=900
        jobs=self.scheduler.tick(self.authorize,lambda *a:"b"*40)
        self.assertNotEqual(jobs,[old])

    def test_failed_scan_not_reused(self):
        self.schedule()
        first=self.tick()[0]
        claim=self.cp.claim()
        self.cp.finish(first,claim["lease"],error_code="scan_failed")
        self.now+=900
        self.assertNotEqual(self.tick(),[first])

    def test_retry_delay_and_cap(self):
        job=self.enqueue()
        claim=self.cp.claim()
        self.assertEqual(claim["attempts"],1)
        self.assertTrue(self.cp.retry(job,claim["lease"],delay=60,max_attempts=2))
        self.assertIsNone(self.cp.claim())
        self.now+=60
        second=self.cp.claim()
        self.assertEqual(second["attempts"],2)
        self.assertFalse(self.cp.retry(job,second["lease"],delay=60,max_attempts=2))
        self.assertEqual(self.cp.get_job(1,self.workspace,job,self.authorize)["status"],"failed")

    def test_rate_limit_delays_schedule(self):
        self.schedule()
        def limited(*args):
            raise GitHubError("limited",status=403,retry_after=120)
        self.assertEqual(self.scheduler.tick(limited,self.resolve),[])
        self.assertEqual(self.tick(),[])
        self.now+=120
        self.assertEqual(len(self.tick()),1)

    def test_revoked_schedule_stops(self):
        self.schedule()
        def denied(*args):
            raise GitHubError("forbidden",status=403)
        self.assertEqual(self.scheduler.tick(denied,self.resolve),[])
        self.now+=1000
        self.assertEqual(self.tick(),[])

    def test_push_and_replay(self):
        self.schedule(on_push=True)
        self.tick()
        self.finish()
        payload={"installation":{"id":7},"repository":{"id":8,"default_branch":"main"},
                 "ref":"refs/heads/main","deleted":False}
        self.assertTrue(self.deliver(payload,"push"))
        self.assertFalse(self.deliver(payload,"push","12345679-abcd-abcd-abcd-123456789abc"))
        self.assertEqual(len(self.tick()),1)

    def test_nondefault_push_ignored(self):
        self.schedule(on_push=True)
        self.tick()
        self.finish()
        self.deliver({"installation":{"id":7},"repository":{"id":8,"default_branch":"main"},
                      "ref":"refs/heads/feature","deleted":False},"push")
        self.assertEqual(self.tick(),[])

    def test_removal_cancels_and_cascades(self):
        self.schedule()
        job=self.tick()[0]
        claim=self.cp.claim()
        self.deliver({"action":"removed","installation":{"id":7},
                      "repositories_removed":[{"id":8}]},"installation_repositories")
        self.assertFalse(self.cp.lease_active(job,claim["lease"]))
        self.assertEqual(self.tick(),[])

    def test_user_revocation(self):
        self.schedule()
        job=self.tick()[0]
        claim=self.cp.claim()
        self.deliver({"action":"revoked","sender":{"id":1}},"github_app_authorization")
        self.assertFalse(self.cp.lease_active(job,claim["lease"]))
        self.assertEqual(self.tick(),[])

    def test_member_cannot_disable_others(self):
        sid=self.schedule()
        with self.assertRaises(ControlError):
            self.scheduler.disable(2,self.workspace,sid)
        self.scheduler.disable(1,self.workspace,sid)
        self.assertEqual(self.tick(),[])
