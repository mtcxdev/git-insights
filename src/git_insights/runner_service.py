"""Single-slot scan runner. No database, user credentials or GitHub App private key."""
from __future__ import annotations

import json
import os
import re
import time
from threading import Event
from datetime import date
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from .github import NoRedirect
from .github_app import AuthorizedRepository, InstallationToken
from .reports import ReportOptions
from .scan import scan, ScanLimits


class RunnerClient:
    def __init__(self, secret, origin=None, access_id=None, access_secret=None):
        if not isinstance(secret,str) or not re.fullmatch(r"[!-~]{32,512}",secret):
            raise ValueError("Invalid runner credential.")
        self.headers={"Authorization":"Bearer "+secret,"Content-Type":"application/json","Accept":"application/json","User-Agent":"git-insights-runner/0.1"}
        self.native=bool(origin)
        if self.native:
            parts=urlsplit(origin)
            if parts.scheme!="https" or not parts.hostname or parts.username or parts.password or parts.path not in ("","/") or parts.query or parts.fragment:
                raise ValueError("Native runner requires a fixed HTTPS origin.")
            if not access_id or not access_secret:
                raise ValueError("Native runner requires Cloudflare Access service credentials.")
            self.headers.update({"CF-Access-Client-Id":access_id,"CF-Access-Client-Secret":access_secret})
            self.origin=origin.rstrip("/")
        else:
            self.origin="http://api:8080"
        self.opener=build_opener(NoRedirect(),ProxyHandler({}))

    def request(self,path,payload,timeout=90):
        if path=="claim":
            route="/runner/claim" if self.native else "/internal/claim"
        else:
            match=re.fullmatch(r"jobs/([a-f0-9]{32})/(active|finish)",path)
            if not match:
                raise ValueError("Invalid runner path.")
            if self.native:
                route="/runner/"+match[2]
                payload={**payload,"job_id":match[1]}
            else:
                route="/internal/"+path
        req=Request(self.origin+route,data=json.dumps(payload).encode(),headers=self.headers,method="POST")
        with self.opener.open(req,timeout=timeout) as response:
            raw=response.read(20*1024*1024+1)
        if len(raw)>20*1024*1024:
            raise ValueError("Runner response exceeded limit.")
        return json.loads(raw)


def runner_event(event, error=None):
    # Deliberately exclude exception messages, URLs, headers, payloads and tokens.
    record = {"event": event}
    if error is not None:
        if isinstance(error, HTTPError):
            record["kind"] = "http"
            record["status"] = error.code
        elif isinstance(error, URLError):
            record["kind"] = "network"
            record["reason"] = type(error.reason).__name__
        else:
            record["kind"] = type(error).__name__
    print(json.dumps(record), flush=True)


def run(client, *, scratch: Path, limits: ScanLimits, poll_seconds: int = 5, stop: Event | None = None):
    """Run a single-slot poller with bounded idle and failure backoff."""
    request=client.request
    stop=stop if stop is not None else Event()
    last_poll_ok = None
    runner_event("runner_started")
    while not stop.is_set():
        try:
            item=request("claim",{},timeout=15)["job"]
            if last_poll_ok is not True:
                runner_event("queue_connected")
            last_poll_ok = True
            if not item:
                stop.wait(poll_seconds)
                continue
            runner_event("scan_claimed")
            job=item["id"]
            lease=item["lease"]
            path="jobs/"+job+"/"
            last_check=0.0
            cancelled=False
            def cancellation():
                nonlocal last_check,cancelled
                if cancelled or stop.is_set():
                    return True
                now=time.monotonic()
                if now-last_check>=2:
                    last_check=now
                    try:
                        cancelled=not request(path+"active",{"lease":lease},timeout=3)["active"]
                    except Exception:
                        cancelled=True
                return cancelled
            try:
                opts=item["options"]
                for key in ("since","until"):
                    if opts.get(key):
                        opts[key]=date.fromisoformat(opts[key])
                opts["paths"]=tuple(opts["paths"])
                report=scan(AuthorizedRepository(**item["repo"]),InstallationToken(**item["grant"]),
                            item["revision"],ReportOptions(**opts),limits=limits,cancelled=cancellation,scratch=scratch)
                if not cancellation():
                    request(path+"finish",{"lease":lease,"report":report})
                    runner_event("scan_published")
            except Exception as error:
                runner_event("scan_failed", error)
                # Do not print repository data, exceptions or credentials.
                try:
                    request(path+"finish",{"lease":lease,"error":"scan_failed"})
                except Exception as error:
                    runner_event("finish_failed", error)
            finally:
                item=None
        except Exception as error:
            runner_event("claim_failed", error)
            last_poll_ok = False
            stop.wait(max(10,poll_seconds))


def protect_supervisor():
    """Linux defense in depth: deny same-UID /proc memory and environment reads.

    This does not sandbox a scan or prevent same-UID filesystem access/signals.
    """
    import ctypes
    import sys
    if sys.platform != "linux":
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE
        raise OSError(ctypes.get_errno(), "Unable to protect runner supervisor")


def main():
    protect_supervisor()
    client=RunnerClient(os.environ["GI_RUNNER_SECRET"],os.environ.get("GI_NATIVE_ORIGIN"),
                        os.environ.get("GI_ACCESS_CLIENT_ID"),os.environ.get("GI_ACCESS_CLIENT_SECRET"))
    run(client,scratch=Path("/scratch"),limits=ScanLimits())


if __name__=="__main__":
    main()
