"""Render web-service entrypoint for a trusted, single-slot test runner."""
from __future__ import annotations

import os
import signal
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit

from .runner_service import RunnerClient, run, protect_supervisor
from .scan import ScanLimits

MIB = 1024 * 1024
# These are conservative per-process and monitored scratch limits, not a
# guarantee of aggregate memory use or a security sandbox.
RENDER_LIMITS = ScanLimits(seconds=180, cpu_seconds=90, memory_bytes=192*MIB,
                           disk_bytes=128*MIB, report_bytes=2*MIB)
POLL_SECONDS = 30


class HealthHandler(BaseHTTPRequestHandler):
    def _respond(self, include_body):
        valid = self.path == "/health"
        body = b"ok\n" if valid else b"not found\n"
        self.send_response(200 if valid else 404)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        if include_body:
            self.wfile.write(body)

    def do_GET(self):
        self._respond(True)

    def do_HEAD(self):
        self._respond(False)

    def log_message(self, *args):
        # Never log inbound URLs or headers.
        pass


class HealthServer(HTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(2)
        return connection, address


def main():
    protect_supervisor()
    origin = os.environ["GI_NATIVE_ORIGIN"]
    if urlsplit(origin).scheme != "https":
        raise ValueError("Render requires the protected native HTTPS runner origin.")
    client = RunnerClient(os.environ["GI_RUNNER_SECRET"], origin,
                          os.environ["GI_ACCESS_CLIENT_ID"], os.environ["GI_ACCESS_CLIENT_SECRET"])
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    server = HealthServer(("0.0.0.0", int(os.environ.get("PORT", "10000"))), HealthHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Render's filesystem is ephemeral; each process uses a private directory.
        with tempfile.TemporaryDirectory(prefix="gi-render-") as scratch:
            run(client, scratch=Path(scratch), limits=RENDER_LIMITS,
                poll_seconds=POLL_SECONDS, stop=stop)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


if __name__ == "__main__":
    main()
