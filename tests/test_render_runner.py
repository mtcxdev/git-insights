import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from git_insights.render_runner import HealthHandler, HealthServer, RENDER_LIMITS, MIB, POLL_SECONDS
from git_insights.runner_service import run, runner_event


class RenderRunnerTests(unittest.TestCase):
    def test_profile(self):
        self.assertEqual(RENDER_LIMITS.memory_bytes, 192*MIB)
        self.assertEqual(RENDER_LIMITS.disk_bytes, 128*MIB)
        self.assertEqual(RENDER_LIMITS.report_bytes, 2*MIB)
        self.assertGreaterEqual(POLL_SECONDS, 30)

    def test_only_health_is_exposed(self):
        server = HealthServer(("127.0.0.1", 0), HealthHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            origin = "http://127.0.0.1:" + str(server.server_port)
            with urlopen(origin+"/health", timeout=3) as res:
                self.assertEqual(res.read(), b"ok\n")
                self.assertEqual(res.headers["Cache-Control"], "no-store")
            with urlopen(Request(origin+"/health", method="HEAD"), timeout=3) as res:
                self.assertEqual(res.read(), b"")
            for path, method, status in (("/runner/claim", "GET", 404), ("/health", "POST", 501)):
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(origin+path, method=method), timeout=3)
                self.assertEqual(error.exception.code, status)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    def test_stop_interrupts_idle_wait(self):
        stop = threading.Event()
        client = MagicMock()
        def claim(*args, **kwargs):
            stop.set()
            return {"job": None}
        client.request.side_effect = claim
        run(client, scratch=Path("."), limits=RENDER_LIMITS, poll_seconds=30, stop=stop)
        client.request.assert_called_once_with("claim", {}, timeout=15)

    def test_poll_errors_do_not_expose_credentials(self):
        from contextlib import redirect_stdout
        from io import StringIO
        output = StringIO()
        with redirect_stdout(output):
            runner_event("claim_failed", HTTPError("https://example.test/private", 403, "fixture secret", {}, None))
        self.assertIn('"status": 403', output.getvalue())
        self.assertNotIn("fixture secret", output.getvalue())
        self.assertNotIn("example.test", output.getvalue())

    def test_supervisor_drops_dumpability_in_child_process(self):
        import subprocess
        import sys
        import os
        if sys.platform != "linux":
            self.skipTest("Linux only")
        subprocess.run([sys.executable, "-c",
                        "import ctypes; from git_insights.runner_service import protect_supervisor; protect_supervisor(); assert ctypes.CDLL(None).prctl(3,0,0,0,0)==0"],
                       env=os.environ.copy(), check=True)
