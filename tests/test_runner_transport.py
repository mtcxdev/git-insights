import json
import unittest
from unittest.mock import MagicMock

from git_insights.runner_service import RunnerClient


class RunnerTransportTests(unittest.TestCase):
    def test_native_https_path_and_credentials(self):
        client=RunnerClient("a"*40,"https://runner.example.test","id","secret")
        opener=MagicMock()
        response=opener.open.return_value.__enter__.return_value
        response.read.return_value=b'{"active":true}'
        client.opener=opener
        job="b"*32
        self.assertTrue(client.request("jobs/"+job+"/active",{"lease":"fixture"},timeout=3)["active"])
        request=opener.open.call_args.args[0]
        self.assertEqual(request.full_url,"https://runner.example.test/runner/active")
        self.assertEqual(json.loads(request.data)["job_id"],job)
        self.assertEqual(request.get_header("Authorization"),"Bearer "+"a"*40)
        self.assertEqual(request.get_header("Cf-access-client-id"),"id")

    def test_reject_untrusted_origin(self):
        for origin in ("http://runner.example.test","https://user@runner.example.test","https://runner.example.test/path"):
            with self.subTest(origin=origin),self.assertRaises(ValueError):
                RunnerClient("a"*40,origin,"id","secret")

    def test_reject_arbitrary_path(self):
        client=RunnerClient("a"*40)
        with self.assertRaises(ValueError):
            client.request("../health",{})
