"""Portable deployment service, including authenticated internal runner endpoints."""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
import re
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

from .api import Application, ApiError, body
from .control import ControlPlane, ControlError
from .github import GitHubError
from .github_app import GitHubApp
from .scheduler import Scheduler
from .sessions import SessionStore


class Service(Application):
    def __init__(self,*args,runner_secret,assets,**kwargs):
        super().__init__(*args,**kwargs)
        if len(runner_secret)<32:
            raise ValueError("Runner secret too short.")
        self.runner_secret=runner_secret
        self.assets=Path(assets).resolve()
        if not (self.assets/"index.html").is_file():
            raise ValueError("Build dashboard assets before starting service.")

    def actor_token(self,actor):
        with self.refresh_lock:
            return self.sessions.actor_token(actor,self.github)

    def actor_authorize(self,actor,iid,rid):
        return self.github.authorize(self.actor_token(actor),actor,iid,rid)

    def schedule_tick(self):
        self.sessions.prune()
        self.control.maintain()
        print(json.dumps({"event":"maintenance",**self.control.operational_summary()}),flush=True)
        self.scheduler.tick(self.actor_authorize,
                            lambda actor,repo:self.default_revision(self.actor_token(actor),repo))

    def route(self,e):
        path=e.get("PATH_INFO","")
        if path.startswith("/internal/"):
            if e["REQUEST_METHOD"]!="POST" or not hmac.compare_digest(
                    e.get("HTTP_AUTHORIZATION","").encode(),("Bearer "+self.runner_secret).encode()):
                raise ApiError(404,"not_found")
            data=json.loads(body(e,20*1024*1024))
            if not isinstance(data,dict):
                raise ValueError("Invalid runner request.")
            if path=="/internal/claim":
                item=self.control.claim(lease_seconds=600)
                if item is None:
                    return self.response(200,{"job":None})
                job,lease=item["id"],item["lease"]
                try:
                    actor=item["requested_by"]
                    token=self.actor_token(actor)
                    repo=self.github.authorize(token,actor,item["installation_id"],item["repository_id"])
                    permissions=("contents","pull_requests","issues","actions") if item["command"]=="engineering" else ("contents",)
                    grant=self.github.issue_scan_token(token,actor,repo.installation_id,repo.repository_id,permissions=permissions, **({"optional_permissions": ("pull_requests", "issues", "actions")} if item["command"] == "comprehensive" else {}))
                    if not self.control.lease_active(job,lease):
                        return self.response(200,{"job":None})
                    opts=asdict(item["options"])
                    for key in ("since","until"):
                        if opts[key]:
                            opts[key]=opts[key].isoformat()
                    return self.response(200,{"job":{"id":job,"lease":lease,"revision":item["revision"],
                                  "options":opts,"repo":asdict(repo),"grant":asdict(grant)}})
                except GitHubError as exc:
                    if self.control.lease_active(job,lease):
                        if exc.retry_after is not None or exc.status in (429,500,502,503,504):
                            self.control.retry(job,lease,delay=max(1,min(86400,exc.retry_after or 60)))
                        else:
                            self.control.finish(job,lease,error_code="authorization")
                    return self.response(200,{"job":None})
            match=re.fullmatch(r"/internal/jobs/([a-f0-9]{32})/(active|finish)",path)
            if not match:
                raise ApiError(404,"not_found")
            job,action=match.groups()
            lease=data["lease"]
            if action=="active":
                return self.response(200,{"active":self.control.lease_active(job,lease)})
            item=self.control.leased_job(job,lease)
            if "report" in data:
                try:
                    self.actor_authorize(item["requested_by"],item["installation_id"],item["repository_id"])
                except GitHubError:
                    self.control.finish(job,lease,error_code="authorization")
                    raise
                self.control.finish(job,lease,report=data["report"])
            else:
                self.control.finish(job,lease,error_code="scan_failed")
            return self.response(200,{"ok":True})
        if e["REQUEST_METHOD"]=="GET" and not path.startswith(("/api/","/auth/","/webhooks/")) and path!="/health":
            if path in ("/","/signin","/login","/dashboard","/dashboard/"):
                if path.startswith("/dashboard"):
                    try:
                        if e.get("HTTP_AUTHORIZATION"):
                            raise ApiError(401,"authentication_required")
                        self.authenticate(e)
                    except ApiError as exc:
                        if exc.status in (401,403):
                            return self.response(302,b"",[("Location","/signin?error=session")])
                        raise
                target=self.assets/"index.html"
            elif path.startswith("/assets/"):
                target=(self.assets/path.lstrip("/")).resolve()
                if not target.is_relative_to(self.assets/"assets"):
                    raise ApiError(404,"not_found")
            else:
                raise ApiError(404,"not_found")
            if not target.is_file():
                raise ApiError(404,"not_found")
            return self.response(200,target.read_bytes(),[
                ("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")],
                mimetypes.guess_type(target.name)[0] or "application/octet-stream")
        return super().route(e)


def from_env():
    origin=os.environ["GI_ORIGIN"]
    path=os.environ.get("GI_DATABASE","/data/control.sqlite")
    github=GitHubApp(app_id=int(os.environ["GITHUB_APP_ID"]),client_id=os.environ["GITHUB_CLIENT_ID"],
                     client_secret=os.environ["GITHUB_CLIENT_SECRET"],
                     private_key=Path(os.environ["GITHUB_PRIVATE_KEY_FILE"]).read_bytes(),
                     callback_url=origin+"/auth/callback")
    control=ControlPlane(path)
    sessions=SessionStore(path,os.environ["GI_SESSION_KEY"].encode())
    return Service(control,sessions,github,Scheduler(control),origin=origin,
                   webhook_secret=os.environ["GITHUB_WEBHOOK_SECRET"].encode(),
                   runner_secret=os.environ["GI_RUNNER_SECRET"],assets=os.environ.get("GI_ASSETS","/app/web"))


def main():
    from waitress import serve
    app=from_env()
    def periodic():
        while True:
            try:
                app.schedule_tick()
            except Exception:
                print("Scheduler tick failed.",file=sys.stderr)
            time.sleep(60)
    threading.Thread(target=periodic,daemon=True).start()
    serve(app,host="0.0.0.0",port=8080,threads=8,max_request_body_size=20*1024*1024,
          channel_timeout=30,expose_tracebacks=False)


if __name__=="__main__":
    main()
