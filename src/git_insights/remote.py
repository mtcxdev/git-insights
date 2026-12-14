"""Remote CLI: use a short-lived token issued by the authenticated dashboard."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError, URLError

from .github import NoRedirect
from .exports import FORMATS


class RemoteError(Exception):
    pass


class RemoteClient:
    def __init__(self, origin, token):
        parts=urlsplit(origin)
        if (parts.scheme!="https" or not parts.hostname or parts.username or parts.password
                or parts.path not in ("","/") or parts.query or parts.fragment):
            raise ValueError("Remote server must be an HTTPS origin.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",token or ""):
            raise ValueError("Set GIT_INSIGHTS_TOKEN to the token generated in dashboard settings.")
        self.origin=origin.rstrip("/")
        self._token=token
        self.opener=build_opener(NoRedirect(),ProxyHandler({}))

    def request(self,path,payload=None):
        if not path.startswith("/api/v1/") or any(ord(c)<32 for c in path):
            raise ValueError("Invalid API path.")
        request=Request(self.origin+path,data=None if payload is None else json.dumps(payload).encode(),
                        headers={"Authorization":"Bearer "+self._token,"Accept":"application/json",
                                 "Content-Type":"application/json"},method="GET" if payload is None else "POST")
        try:
            with self.opener.open(request,timeout=30) as response:
                raw=response.read(32*1024*1024+1)
                if len(raw)>32*1024*1024:
                    raise RemoteError("Response too large.")
                return raw
        except HTTPError as exc:
            status=exc.code
            exc.close()
            raise RemoteError(f"Remote request failed (HTTP {status}).") from None
        except (URLError,OSError):
            raise RemoteError("Remote connection failed.") from None


def object_id(value):
    if not re.fullmatch(r"[a-f0-9]{32}",value):
        raise argparse.ArgumentTypeError("Expected a workspace or job ID.")
    return value


def main(argv):
    parser=argparse.ArgumentParser(prog="git-insights remote")
    parser.add_argument("--server",default=os.environ.get("GIT_INSIGHTS_SERVER"))
    commands=parser.add_subparsers(dest="action",required=True)
    commands.add_parser("account")
    commands.add_parser("installations")
    commands.add_parser("logout")
    discover=commands.add_parser("discover")
    discover.add_argument("installation",type=int)
    create=commands.add_parser("workspace-create")
    create.add_argument("name")
    for action in ("workspace","connect","scan","status","report","cancel"):
        p=commands.add_parser(action)
        p.add_argument("workspace",type=object_id)
        if action=="connect":
            p.add_argument("installation",type=int)
            p.add_argument("repository",type=int)
        if action=="scan":
            p.add_argument("repository",type=int)
            p.add_argument("--revision")
            p.add_argument("--command",choices=["overview","contributors","activity","churn","hotspots","health","engineering","comprehensive"],default="overview")
            p.add_argument("--since")
            p.add_argument("--until")
        if action in ("status","report","cancel"):
            p.add_argument("job",type=object_id)
        if action=="report":
            p.add_argument("--format",choices=FORMATS,default="json")
    args=parser.parse_args(argv)
    try:
        client=RemoteClient(args.server or "",os.environ.get("GIT_INSIGHTS_TOKEN",""))
        prefix="/api/v1"
        action=args.action
        data=None
        if action=="account":
            path=prefix+"/dashboard"
        elif action=="installations":
            path=prefix+"/installations"
        elif action=="discover":
            path=prefix+f"/installations/{args.installation}/repositories"
        elif action=="logout":
            path=prefix+"/logout";data={}
        elif action=="workspace-create":
            path=prefix+"/workspaces";data={"name":args.name}
        else:
            base=prefix+"/workspaces/"+args.workspace
            if action=="workspace":
                path=base+"/dashboard"
            elif action=="connect":
                path=base+"/repositories";data={"installation_id":args.installation,"repository_id":args.repository}
            elif action=="scan":
                path=base+"/jobs";data={"repository_id":args.repository,"revision":args.revision,
                                        "options":{"command":args.command,"since":args.since,"until":args.until}}
            else:
                path=base+"/jobs/"+args.job
                if action=="report":
                    path+="/export?"+urlencode({"format":args.format})
                elif action=="cancel":
                    path+="/cancel";data={}
        raw=client.request(path,data)
        if action=="report":
            sys.stdout.buffer.write(raw)
        else:
            print(json.dumps(json.loads(raw),ensure_ascii=True,indent=2))
        return 0
    except (RemoteError,ValueError,OSError):
        print("git-insights remote: request failed; verify server, token and access.",file=sys.stderr)
        return 1
