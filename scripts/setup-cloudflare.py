"""Generate local native Worker configs. Does not deploy or provision by default."""
from pathlib import Path
import json
import re
import subprocess
import uuid
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
CF=ROOT/"cloudflare"

def ask(label,default=None):
    value=input(label+(f" [{default}]" if default else "")+": ").strip() or default
    if not value:
        raise ValueError("Required value.")
    return value

def origin(label):
    value=ask(label)
    parts=urlsplit(value)
    if parts.scheme!="https" or not parts.hostname or parts.username or parts.password or parts.path or parts.query or parts.fragment or parts.port:
        raise ValueError("Enter an HTTPS custom domain without a path.")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+",parts.hostname):
        raise ValueError("Invalid hostname.")
    return value,parts.hostname

def name(label,default):
    value=ask(label,default)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}",value):
        raise ValueError("Invalid resource name.")
    return value

def main():
    targets=[CF/"wrangler.auth.local.jsonc",CF/"wrangler.native.local.jsonc"]
    if any(p.exists() for p in targets):
        raise SystemExit("Local config exists. Remove it manually to regenerate.")
    print("Native Cloudflare setup. Authenticate Wrangler and select the intended account first.")
    public,public_host=origin("Public dashboard HTTPS origin")
    runner,runner_host=origin("Protected runner HTTPS origin")
    if runner_host==public_host:
        raise ValueError("Use separate runner ingress.")
    db=name("D1 database","git-insights")
    bucket=name("Private R2 bucket","git-insights-private-reports")
    queue=name("Scan queue","git-insights-scans")
    dlq=name("Dead-letter queue","git-insights-scans-dlq")
    auth=name("Auth Worker","git-insights-native-auth")
    jobs=name("Jobs Worker","git-insights-native-jobs")
    if auth==jobs or queue==dlq:
        raise ValueError("Resource names must be distinct within their type.")
    account=ask("Cloudflare account ID")
    if not re.fullmatch(r"[a-fA-F0-9]{32}",account):
        raise ValueError("Expected account ID.")
    app=ask("GitHub App ID")
    if not re.fullmatch(r"[1-9][0-9]*",app):
        raise ValueError("Expected numeric App ID.")
    client=ask("GitHub client ID")
    if not re.fullmatch(r"[A-Za-z0-9_-]+",client):
        raise ValueError("Invalid client ID.")
    print("Resources required: D1",db,"R2",bucket,"Queues",queue,dlq)
    print("Provision them in the selected Cloudflare account, then copy the D1 database UUID.")
    dbid=str(uuid.UUID(ask("D1 database UUID")))
    configs=[]
    for source,worker,host in (("wrangler.auth.jsonc",auth,public_host),("wrangler.native.jsonc",jobs,runner_host)):
        config=json.loads((CF/source).read_text())
        config.update(name=worker,account_id=account,routes=[{"pattern":host,"custom_domain":True}])
        config["d1_databases"][0].update(database_name=db,database_id=dbid)
        config["r2_buckets"][0]["bucket_name"]=bucket
        config["queues"]["producers"][0]["queue"]=queue
        if "consumers" in config["queues"]:
            config["queues"]["consumers"][0].update(queue=queue,dead_letter_queue=dlq)
            config["services"][0]["service"]=auth
        else:
            config["vars"].update(PUBLIC_ORIGIN=public,GITHUB_APP_ID=app,GITHUB_CLIENT_ID=client)
        configs.append(config)
    for path,config in zip(targets,configs):
        with path.open("x",encoding="utf-8") as out:
            json.dump(config,out,indent=2)
            out.write("\n")
    print("Generated local configs. No credentials written and no resources deployed.")
    print("Configure Access service-auth on",runner,"before exposing it. Follow docs/native-deployment.md for secrets, migrations and deployment order.")

if __name__=="__main__":
    main()
