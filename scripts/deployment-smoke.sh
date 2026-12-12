#!/bin/sh
set -eu
test ! -e .env
key="$(mktemp)"
cleanup() { docker compose down -v >/dev/null 2>&1 || true; rm -f "$key" .env; }
trap cleanup EXIT
printf 'CI fixture only, not a real key\n' > "$key"
chmod 644 "$key"
python - "$key" <<'PY'
import sys, secrets, base64
from pathlib import Path
Path(".env").write_text("GI_ORIGIN=https://example.test\nGITHUB_APP_ID=1\nGITHUB_CLIENT_ID=fixture\nGITHUB_CLIENT_SECRET=fixture\nGITHUB_WEBHOOK_SECRET=fixture\nGITHUB_PRIVATE_KEY_FILE="+sys.argv[1]+"\nGI_SESSION_KEY="+base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()+"\nGI_RUNNER_SECRET="+secrets.token_urlsafe(48)+"\n")
PY
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 120
curl --fail --silent http://127.0.0.1:8080/health
curl --fail --silent http://127.0.0.1:8080/ >/dev/null
test "$(curl --silent -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/api/v1/dashboard)" = 401
test "$(curl --silent -o /dev/null -w '%{http_code}' -X POST http://127.0.0.1:8080/internal/claim)" = 404
docker compose exec -T runner sh -c 'test ! -e /data/control.sqlite && test ! -e /run/keys/github.pem && test -w /scratch'
