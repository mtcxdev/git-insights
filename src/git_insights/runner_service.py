"""Single-slot scan runner. No database, user credentials or GitHub App private key."""
from __future__ import annotations

import json
import os
import time
from datetime import date
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler

from .github import NoRedirect
from .github_app import AuthorizedRepository, InstallationToken
from .reports import ReportOptions
from .scan import scan, ScanLimits


def main():
    secret=os.environ["GI_RUNNER_SECRET"]
    # Fixed Compose service endpoint, never a URL supplied by a job.
    opener=build_opener(NoRedirect(),ProxyHandler({}))
    def request(path,payload,timeout=90):
        req=Request("http://api:8080/internal/"+path,data=json.dumps(payload).encode(),
                    headers={"Authorization":"Bearer "+secret,"Content-Type":"application/json"},method="POST")
        with opener.open(req,timeout=timeout) as response:
            raw=response.read(20*1024*1024+1)
        if len(raw)>20*1024*1024:
            raise ValueError("Runner response exceeded limit.")
        return json.loads(raw)
    scratch=Path("/scratch")
    limits=ScanLimits()
    while True:
        try:
            item=request("claim",{})["job"]
            if not item:
                time.sleep(5)
                continue
            job=item["id"]
            lease=item["lease"]
            path="jobs/"+job+"/"
            last_check=0.0
            cancelled=False
            def cancellation():
                nonlocal last_check,cancelled
                if cancelled:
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
            except Exception:
                # Do not print repository data, exceptions or credentials.
                try:
                    request(path+"finish",{"lease":lease,"error":"scan_failed"})
                except Exception:
                    pass
            finally:
                item=None
        except Exception:
            time.sleep(10)


if __name__=="__main__":
    main()
