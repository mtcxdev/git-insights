"""Portable WSGI API. Serve behind a trusted HTTPS reverse proxy, never expose raw WSGI."""
from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import asdict
from datetime import date
from http.cookies import SimpleCookie
from http import HTTPStatus
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from .control import ControlError, CapacityError
from .exports import FORMATS, export_report
from .github import GitHubError, GitHubClient
from .reports import ReportOptions
from .github_app import positive_id

ID = r"[a-f0-9]{32}"
MAX_REQUEST = 65536


class ApiError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def body(environ, maximum=MAX_REQUEST):
    try:
        n = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise ApiError(400,"invalid_length")
    if not 0 <= n <= maximum:
        raise ApiError(413,"request_too_large")
    raw = environ["wsgi.input"].read(n)
    if len(raw) != n:
        raise ApiError(400,"incomplete_request")
    return raw


def json_body(environ):
    if environ.get("CONTENT_TYPE","").split(";")[0].strip() != "application/json":
        raise ApiError(415,"json_required")
    try:
        result = json.loads(body(environ))
        if not isinstance(result,dict):
            raise ValueError
        return result
    except (ValueError,UnicodeError,RecursionError):
        raise ApiError(400,"invalid_json") from None


def options_from_json(value):
    if not isinstance(value,dict) or set(value)-{"command","since","until","author","paths","group","limit"}:
        raise ValueError("Invalid report options.")
    opts=dict(value)
    for key in ("since","until"):
        if opts.get(key) is not None:
            opts[key]=date.fromisoformat(opts[key])
    paths=opts.get("paths",[])
    if not isinstance(paths,list) or any(not isinstance(p,str) for p in paths):
        raise ValueError("Invalid paths.")
    opts["paths"]=tuple(paths)
    for key in ("command","group","author"):
        if key in opts and opts[key] is not None and not isinstance(opts[key],str):
            raise ValueError("Invalid options.")
    if "limit" in opts and opts["limit"] is not None and type(opts["limit"]) is not int:
        raise ValueError("Invalid limit.")
    return ReportOptions(**opts)


def cookie(environ,name):
    try:
        cookies=SimpleCookie(environ.get("HTTP_COOKIE",""))
        return cookies[name].value if name in cookies else ""
    except Exception:
        return ""


class Application:
    def __init__(self, control, sessions, github, scheduler, *, origin, webhook_secret,
                 resolve_revision=None, clock=time.time):
        parsed=urlsplit(origin)
        if parsed.scheme!="https" or not parsed.netloc or parsed.path or parsed.query or parsed.fragment or parsed.username:
            raise ValueError("Origin must be a fixed HTTPS origin.")
        if github.callback_url != origin+"/auth/callback":
            raise ValueError("Callback must match the configured origin.")
        self.control,self.sessions,self.github,self.scheduler=control,sessions,github,scheduler
        self.origin,self.webhook_secret,self.resolve_revision,self.clock=origin,webhook_secret,resolve_revision or self.default_revision,clock
        self.refresh_lock=Lock()

    @staticmethod
    def default_revision(token, repo):
        owner,name=repo.full_name.split("/",1)
        return GitHubClient(token).default_revision(owner,name,repo.repository_id)

    @staticmethod
    def response(status,payload,headers=(),content_type="application/json; charset=utf-8"):
        raw=payload if isinstance(payload,bytes) else json.dumps(payload,ensure_ascii=True).encode()
        return status,raw,[("Content-Type",content_type),*headers]

    def __call__(self,environ,start_response):
        try:
            status,raw,headers=self.route(environ)
        except ApiError as exc:
            status,raw,headers=self.response(exc.status,{"error":exc.code})
        except CapacityError:
            status,raw,headers=self.response(429,{"error":"queue_capacity"},[("Retry-After","60")])
        except ControlError:
            status,raw,headers=self.response(404,{"error":"resource_unavailable"})
        except GitHubError as exc:
            status=429 if exc.retry_after is not None or exc.status==429 else 403 if exc.status in (401,403,404) else 502
            status,raw,headers=self.response(status,{"error":"github_unavailable"})
        except (ValueError,TypeError,KeyError):
            status,raw,headers=self.response(400,{"error":"invalid_request"})
        except Exception:
            status,raw,headers=self.response(500,{"error":"internal_error"})
        headers += [("Cache-Control","no-store"),("X-Content-Type-Options","nosniff"),
                    ("Referrer-Policy","no-referrer"),("Content-Length",str(len(raw)))]
        start_response(f"{status} {HTTPStatus(status).phrase}",headers)
        return [raw]

    def authenticate(self,environ):
        auth=environ.get("HTTP_AUTHORIZATION","")
        bearer=auth.startswith("Bearer ")
        if auth and not bearer:
            raise ApiError(401,"authentication_required")
        sid=(self.sessions.resolve_cli_token(auth[7:]) or "") if bearer else cookie(environ,"__Host-gi_session")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",sid):
            raise ApiError(401,"authentication_required")
        # Cookie mutations require both a fixed same-origin header and JSON.
        if not bearer and environ["REQUEST_METHOD"] not in ("GET","HEAD"):
            if environ.get("HTTP_ORIGIN") != self.origin:
                raise ApiError(403,"origin_required")
        with self.refresh_lock:
            found=self.sessions.read(sid)
            if not found:
                raise ApiError(401,"authentication_required")
            uid,tokens=found
            if tokens.expires_at<=self.clock()+60:
                updated=self.github.refresh(tokens.refresh_token)
                if not self.sessions.replace_tokens(sid,tokens.refresh_token,updated):
                    raise ApiError(401,"authentication_required")
                tokens=updated
        if not self.control.consume_request(uid):
            raise ApiError(429,"rate_limited")
        identity=self.github.identity(tokens.access_token)
        if identity.id!=uid:
            self.sessions.revoke(sid)
            raise ApiError(401,"authentication_required")
        return sid,identity,tokens.access_token

    def route(self,e):
        method,path=e["REQUEST_METHOD"],e.get("PATH_INFO","")
        query=parse_qs(e.get("QUERY_STRING",""),max_num_fields=12)
        if method=="GET" and path=="/health":
            return self.response(200,{"status":"ok"})
        if method=="GET" and path=="/auth/login":
            browser=secrets.token_urlsafe(32)
            url=self.github.begin_login(self.sessions,browser)
            return self.response(302,b"",[("Location",url),("Set-Cookie","__Host-gi_oauth="+browser+"; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=600")])
        if method=="GET" and path=="/auth/callback":
            tokens=self.github.finish_login(self.sessions,cookie(e,"__Host-gi_oauth"),
                                           query.get("state",[""])[0],query.get("code",[""])[0])
            identity=self.github.identity(tokens.access_token)
            self.control.register_identity(identity)
            sid=self.sessions.create(identity,tokens)
            old=cookie(e,"__Host-gi_session")
            if old:
                self.sessions.revoke(old)
            return self.response(302,b"",[("Location","/dashboard"),("Set-Cookie","__Host-gi_session="+sid+"; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=86400"),("Set-Cookie","__Host-gi_oauth=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0")])
        if method=="POST" and path=="/webhooks/github":
            headers={k[5:].replace("_","-"):v for k,v in e.items() if k.startswith("HTTP_")}
            accepted=self.scheduler.webhook(body(e,2*1024*1024),headers,self.webhook_secret)
            return self.response(200,{"accepted":accepted})
        if not path.startswith("/api/v1/"):
            raise ApiError(404,"not_found")
        sid,identity,token=self.authenticate(e)
        actor=identity.id
        authorize=lambda uid,iid,rid:self.github.authorize(token,uid,iid,rid) if uid==actor else None
        if method=="POST" and path=="/api/v1/cli-token":
            if e.get("HTTP_AUTHORIZATION"):
                raise ApiError(403,"browser_session_required")
            json_body(e)
            return self.response(201,{"token":self.sessions.issue_cli_token(sid)})
        if method=="POST" and path=="/api/v1/logout":
            if e.get("HTTP_AUTHORIZATION"):
                self.sessions.revoke_cli_token(e["HTTP_AUTHORIZATION"][7:])
            else:
                self.sessions.revoke(sid)
            return self.response(200,{"ok":True},[("Set-Cookie","__Host-gi_session=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0")])
        if method=="DELETE" and path=="/api/v1/account":
            if e.get("HTTP_AUTHORIZATION"):
                raise ApiError(403,"browser_session_required")
            if json_body(e).get("confirm")!="DELETE":
                raise ApiError(400,"confirmation_required")
            self.control.delete_account(actor)
            self.sessions.revoke_user(actor)
            return self.response(200,{"ok":True},[("Set-Cookie","__Host-gi_session=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0")])
        match=re.fullmatch(r"/api/v1/workspaces/("+ID+r")",path)
        if method=="DELETE" and match:
            if json_body(e).get("confirm")!="DELETE":
                raise ApiError(400,"confirmation_required")
            self.control.delete_workspace(actor,match[1])
            return self.response(200,{"ok":True})
        if method=="GET" and path=="/api/v1/dashboard":
            return self.response(200,{"account":asdict(identity),"workspaces":self.control.workspaces(actor)})
        if path=="/api/v1/workspaces" and method=="POST":
            return self.response(201,{"id":self.control.create_workspace(actor,json_body(e)["name"])})
        if path=="/api/v1/installations" and method=="GET":
            return self.response(200,self.github.installations(token))
        match=re.fullmatch(r"/api/v1/installations/([1-9][0-9]*)/repositories",path)
        if match and method=="GET":
            return self.response(200,[asdict(row) for row in self.github.repositories(token,int(match[1]))])
        match=re.fullmatch(r"/api/v1/workspaces/("+ID+r")/(.+)",path)
        if not match:
            raise ApiError(404,"not_found")
        workspace,rest=match.groups()
        if method=="GET" and rest=="dashboard":
            repositories=self.control.repositories(actor,workspace,authorize)
            jobs=self.control.list_jobs(actor,workspace,authorize)
            return self.response(200,{"repositories":repositories,"jobs":jobs})
        if method=="POST" and rest=="repositories":
            data=json_body(e)
            self.control.connect_repository(actor,workspace,positive_id(data["installation_id"]),
                                            positive_id(data["repository_id"]),authorize)
            return self.response(201,{"ok":True})
        match=re.fullmatch(r"repositories/([1-9][0-9]*)",rest)
        if method=="DELETE" and match:
            if json_body(e).get("confirm")!="DELETE":
                raise ApiError(400,"confirmation_required")
            self.control.disconnect(actor,workspace,int(match[1]))
            return self.response(200,{"ok":True})
        if method=="POST" and rest=="jobs":
            data=json_body(e)
            rid=positive_id(data["repository_id"])
            opts=options_from_json(data.get("options",{}))
            revision=data.get("revision")
            if revision is None:
                if self.resolve_revision is None:
                    raise ApiError(503,"revision_resolver_unavailable")
                with self.control._transaction() as db:
                    self.control._member(db,actor,workspace,("owner","member"))
                    repo=self.control._repository(db,workspace,rid)
                verified=self.control._check_access(actor,repo,authorize)
                revision=self.resolve_revision(token,verified)
            job=self.control.enqueue(actor,workspace,rid,revision,opts,authorize)
            return self.response(202,{"id":job})
        match=re.fullmatch(r"jobs/("+ID+r")(?:/(report|export|cancel))?",rest)
        if match:
            job,action=match.groups()
            if method=="GET" and action is None:
                return self.response(200,self.control.get_job(actor,workspace,job,authorize))
            if method=="GET" and action=="report":
                return self.response(200,self.control.get_report(actor,workspace,job,authorize))
            if method=="GET" and action=="export":
                fmt=query.get("format",["json"])[0]
                if fmt not in FORMATS:
                    raise ValueError("Unknown format.")
                report=self.control.get_report(actor,workspace,job,authorize)
                content=export_report(report,fmt).encode()
                ext={"markdown":"md"}.get(fmt,fmt)
                mime={"json":"application/json","csv":"text/csv","markdown":"text/markdown","html":"text/html"}[fmt]
                return self.response(200,content,[("Content-Disposition",'attachment; filename="git-insights.'+ext+'"'),
                                     ("Content-Security-Policy","default-src 'none'; sandbox")],mime+"; charset=utf-8")
            if method=="POST" and action=="cancel":
                self.control.cancel(actor,workspace,job,authorize)
                return self.response(200,{"ok":True})
        raise ApiError(404,"not_found")
