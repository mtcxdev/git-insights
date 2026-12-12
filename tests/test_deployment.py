import unittest
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from git_insights.control import ControlPlane
from git_insights.sessions import SessionStore
from git_insights.github_app import Identity, UserTokens


class DeploymentTests(unittest.TestCase):
    def test_actor_grant_is_session_bound(self):
        try:
            from cryptography.fernet import Fernet
        except ImportError:
            self.skipTest("Optional server dependency")
        with tempfile.TemporaryDirectory() as tmp:
            from git_insights.github import GitHubError
            now=1000
            store=SessionStore(Path(tmp)/"db",Fernet.generate_key(),clock=lambda:now)
            sid=store.create(Identity(1,"fixture"),UserTokens("access","refresh",2000,3000))
            self.assertEqual(store.actor_token(1,None),"access")
            store.revoke(sid)
            with self.assertRaises(GitHubError):
                store.actor_token(1,None)

    def test_actor_grant_refresh(self):
        try:
            from cryptography.fernet import Fernet
        except ImportError:
            self.skipTest("Optional server dependency")
        with tempfile.TemporaryDirectory() as tmp:
            now=[1000]
            store=SessionStore(Path(tmp)/"db",Fernet.generate_key(),clock=lambda:now[0])
            sid=store.create(Identity(1,"fixture"),UserTokens("old","refresh",1100,3000))
            now[0]=1090
            github=SimpleNamespace(refresh=lambda token:UserTokens("new","new-refresh",2000,3000))
            self.assertEqual(store.actor_token(1,github),"new")
            self.assertEqual(store.read(sid)[1].access_token,"new")
