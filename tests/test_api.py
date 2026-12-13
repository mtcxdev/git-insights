import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from git_insights.api import Application
from git_insights.control import ControlPlane
from git_insights.github_app import AuthorizedRepository, Identity, UserTokens
from git_insights.github import GitHubError
from git_insights.sessions import SessionStore
from git_insights.scheduler import Scheduler
from git_insights.remote import RemoteClient
from git_insights.dispatcher import dispatch_one
from git_insights.reports import ReportOptions

SHA="a"*40
ORIGIN="https://example.test"


class Github:
    callback_url=ORIGIN+"/auth/callback"
    def identity(self,token):
        return Identity(1 if token=="user1" else 2,"example")
    def authorize(self,token,uid,iid,rid):
        if token!="user1" or uid!=1 or iid!=7 or rid!=8:
            raise GitHubError("denied",status=403)
        return AuthorizedRepository(iid,rid,"owner/repo",True)
    def issue_scan_token(self,*args,**kwargs):
        return object()


class ApiTests(unittest.TestCase):
    def setUp(self):
        try:
            from cryptography.fernet import Fernet
        except ImportError:
            self.skipTest("Optional server dependency")
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)/"data.db"
        self.cp=ControlPlane(path)
        self.sessions=SessionStore(path,Fernet.generate_key())
        self.gh=Github()
        self.app=Application(self.cp,self.sessions,self.gh,Scheduler(self.cp),origin=ORIGIN,
                             webhook_secret=b"secret",resolve_revision=lambda *a:SHA)
        for uid in (1,2):
            identity=Identity(uid,"example")
            self.cp.register_identity(identity)
            now=time.time()
            sid=self.sessions.create(identity,UserTokens(f"user{uid}","refresh",now+3600,now+7200))
            setattr(self,f"sid{uid}",sid)
        self.workspace=self.cp.create_workspace(1,"Team")
        self.base="/api/v1/workspaces/"+self.workspace
        self.cp.connect_repository(1,self.workspace,7,8,lambda *a: self.gh.authorize("user1",*a))

    def call(self,path,method="GET",payload=None,*,sid=None,origin=ORIGIN,bearer=None):
        raw=json.dumps(payload or {}).encode() if method in ("POST","DELETE") else b""
        path,_,query=path.partition("?")
        env={"REQUEST_METHOD":method,"PATH_INFO":path,"QUERY_STRING":query,
             "CONTENT_LENGTH":str(len(raw)),"CONTENT_TYPE":"application/json",
             "wsgi.input":io.BytesIO(raw),"HTTP_ORIGIN":origin}
        if sid:
            env["HTTP_COOKIE"]="__Host-gi_session="+sid
        if bearer:
            env["HTTP_AUTHORIZATION"]="Bearer "+bearer
        response=[]
        result=b"".join(self.app(env,lambda status,headers:response.extend([status,dict(headers)])))
        return int(response[0].split()[0]),response[1],result

    def test_account_delete_requires_confirmation_and_revokes_sessions(self):
        shared=self.cp.create_workspace(2,"Other")
        self.cp.add_member(2,shared,1,"member")
        cli=self.sessions.issue_cli_token(self.sid1)
        self.assertEqual(self.call("/api/v1/account","DELETE",{"confirm":"DELETE"},bearer=cli)[0],403)
        self.assertEqual(self.call("/api/v1/account","DELETE",{},sid=self.sid1)[0],400)
        self.assertEqual(self.call("/api/v1/account","DELETE",{"confirm":"DELETE"},sid=self.sid1)[0],200)
        self.assertEqual(self.call("/api/v1/dashboard",sid=self.sid1)[0],401)
        self.assertEqual(self.call("/api/v1/dashboard",bearer=cli)[0],401)
        self.assertEqual([w["id"] for w in self.cp.workspaces(2)],[shared])

    def test_workspace_delete_owner_only(self):
        self.cp.add_member(1,self.workspace,2,"member")
        self.assertEqual(self.call(self.base,"DELETE",{"confirm":"DELETE"},sid=self.sid2)[0],404)
        self.assertEqual(self.call(self.base,"DELETE",{},sid=self.sid1)[0],400)
        self.assertEqual(self.call(self.base,"DELETE",{"confirm":"DELETE"},sid=self.sid1)[0],200)
        self.assertEqual(self.cp.workspaces(1),[])

    def test_auth_required(self):
        self.assertEqual(self.call("/api/v1/dashboard")[0],401)

    def test_csrf(self):
        self.assertEqual(self.call("/api/v1/workspaces","POST",{"name":"x"},
                         sid=self.sid1,origin="https://evil.test")[0],403)

    def test_cross_tenant(self):
        self.assertEqual(self.call(self.base+"/dashboard",sid=self.sid2)[0],404)

    def test_scan_and_export(self):
        status,_,raw=self.call(self.base+"/jobs","POST",{"repository_id":8},sid=self.sid1)
        self.assertEqual(status,202)
        job=json.loads(raw)["id"]
        claim=self.cp.claim()
        self.cp.finish(job,claim["lease"],report={"schema_version":1,"command":"overview",
                      "scope":{"resolved_revision":SHA},"result":{"commits":1}})
        status,headers,raw=self.call(self.base+"/jobs/"+job+"/export?format=html",sid=self.sid1)
        self.assertEqual(status,200)
        self.assertIn("attachment",headers["Content-Disposition"])
        self.assertEqual(headers["Cache-Control"],"no-store")
        self.assertIn(b"<!doctype html>",raw)
        self.assertEqual(self.call(self.base+"/jobs/"+job+"/report",sid=self.sid2)[0],404)

    def test_cli_token_rotation(self):
        status,_,raw=self.call("/api/v1/cli-token","POST",sid=self.sid1)
        self.assertEqual(status,201)
        token=json.loads(raw)["token"]
        self.assertEqual(self.call("/api/v1/dashboard",bearer=token)[0],200)
        self.assertEqual(self.call("/api/v1/dashboard",bearer=self.sid1)[0],401)
        self.call("/api/v1/cli-token","POST",sid=self.sid1)
        self.assertEqual(self.call("/api/v1/dashboard",bearer=token)[0],401)

    def test_dispatch(self):
        auth=lambda *a:self.gh.authorize("user1",*a)
        job=self.cp.enqueue(1,self.workspace,8,SHA,ReportOptions(),auth)
        def fixture(repo,grant,revision,options,**kwargs):
            self.assertFalse(kwargs["cancelled"]())
            return {"schema_version":1,"command":"overview","scope":{"resolved_revision":revision},"result":{}}
        self.assertTrue(dispatch_one(self.cp,self.gh,lambda uid:"user1",scan_fn=fixture))
        self.assertEqual(self.cp.get_job(1,self.workspace,job,auth)["status"],"succeeded")


class RemoteTests(unittest.TestCase):
    def test_reject_insecure_server(self):
        with self.assertRaises(ValueError):
            RemoteClient("http://example.test","a"*43)

    def test_reject_credential_in_origin(self):
        with self.assertRaises(ValueError):
            RemoteClient("https://user@example.test","a"*43)
