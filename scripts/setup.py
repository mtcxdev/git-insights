"""Generate deployment configuration without printing secrets or overwriting existing files."""
import base64
import getpass
import os
import re
import secrets
from pathlib import Path
from urllib.parse import urlsplit


def ask(label,default="",secret=False):
    value=(getpass.getpass(label+": ") if secret else input(label+(" ["+default+"]" if default else "")+": ")).strip() or default
    if not value or any(c in value for c in ("\r","\n","\0","'")):
        raise ValueError("Invalid configuration value.")
    return value


def main():
    target=Path(".env")
    if target.exists():
        raise SystemExit(".env already exists; edit it manually. No secrets replaced.")
    print("Git Insights self-hosted setup. Configure a GitHub App using docs/deployment.md.")
    origin=ask("Public HTTPS origin")
    p=urlsplit(origin)
    if p.scheme!="https" or not p.hostname or p.path or p.query or p.fragment or p.username or p.password:
        raise ValueError("Expected HTTPS origin without a path.")
    app=ask("GitHub App numeric ID")
    if not re.fullmatch(r"[1-9][0-9]*",app):
        raise ValueError("Expected numeric App ID.")
    key=Path(ask("GitHub private key PEM path")).expanduser().resolve()
    if not key.is_file():
        raise ValueError("PEM file not found.")
    values={
        "GI_ORIGIN":origin,"GITHUB_APP_ID":app,
        "GITHUB_CLIENT_ID":ask("GitHub client ID"),
        "GITHUB_CLIENT_SECRET":ask("GitHub client secret",secret=True),
        "GITHUB_WEBHOOK_SECRET":ask("GitHub webhook secret",secret=True),
        "GITHUB_PRIVATE_KEY_FILE":str(key),
        "GI_SESSION_KEY":base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "GI_RUNNER_SECRET":secrets.token_urlsafe(48),
    }
    if any("'" in v or "\n" in v or "\r" in v for v in values.values()):
        raise ValueError("Invalid environment value.")
    fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w") as out:
        out.write("".join(k+"='"+v+"'\n" for k,v in values.items()))
    print("Created .env. Protect it and the PEM file; configure the HTTPS reverse proxy, then run docker compose up -d --build.")


if __name__=="__main__":
    main()
