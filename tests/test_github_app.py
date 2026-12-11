import base64
import hashlib
import hmac
import json
import unittest
from urllib.parse import parse_qs, urlsplit

from git_insights.github import GitHubError
from git_insights.github_app import GitHubApp, app_jwt
from git_insights.webhooks import verify_delivery


class Store:
    """Test-only state store; deployment must use atomic durable storage."""
    def __init__(self):
        self.rows = {}

    def save(self, attempt):
        self.rows[attempt.state] = attempt

    def consume(self, state, browser_session, now):
        a = self.rows.get(state)
        if a and a.browser_session == browser_session and a.expires_at > now:
            return self.rows.pop(state)


class Transport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append((method, url, headers, payload))
        return self.responses.pop(0)


def app(transport, clock=lambda: 1000):
    return GitHubApp(app_id=42, client_id="client", client_secret="secret",
                     private_key=b"fixture", callback_url="https://example.test/callback",
                     signer=lambda key, message: b"signature", clock=clock, transport=transport)


def token_response():
    return {"access_token": "user-token", "expires_in": 28800,
            "refresh_token": "refresh-token", "refresh_token_expires_in": 100000}


def installations():
    return {"total_count": 1, "installations": [{"id": 7, "app_id": 42,
             "account": {"login": "org"}, "suspended_at": None}]}


def repositories():
    return {"total_count": 1, "repositories": [{"id": 8, "full_name": "org/private", "private": True}]}


def scan_response():
    return {"token": "installation-token", "expires_at": "1970-01-01T01:16:40Z",
            "permissions": {"metadata": "read", "contents": "read"}, "repositories": [{"id": 8}]}


class AuthTests(unittest.TestCase):
    def test_jwt_claims(self):
        value = app_jwt(42, b"key", now=1000, signer=lambda k, m: b"sig")
        _, payload, signature = value.split(".")
        decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        self.assertEqual(decoded, {"iss": "42", "iat": 940, "exp": 1540})
        self.assertEqual(signature, "c2ln")

    def test_real_rsa_signature(self):
        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding, rsa
        except ImportError:
            self.skipTest("Optional server crypto dependency not installed")
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        value = app_jwt(42, pem, now=1000)
        signing_input, signature = value.rsplit(".", 1)
        key.public_key().verify(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)),
                                signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())

    def test_pkce_and_single_use(self):
        t = Transport(token_response())
        client, store = app(t), Store()
        params = parse_qs(urlsplit(client.begin_login(store, "session")).query)
        state = params["state"][0]
        attempt = store.rows[state]
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["code_challenge"][0],
                         base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest()).rstrip(b"=").decode())
        with self.assertRaises(GitHubError):
            client.finish_login(store, "different", state, "code")
        tokens = client.finish_login(store, "session", state, "code")
        self.assertEqual(tokens.expires_at, 29800)
        self.assertNotIn("user-token", repr(tokens))
        self.assertEqual(t.calls[0][3]["code_verifier"], attempt.verifier)
        with self.assertRaises(GitHubError):
            client.finish_login(store, "session", state, "code")
        self.assertEqual(len(t.calls), 1)

    def test_expired_state(self):
        now = [1000]
        t = Transport()
        client, store = app(t, lambda: now[0]), Store()
        state = parse_qs(urlsplit(client.begin_login(store, "session")).query)["state"][0]
        now[0] += 601
        with self.assertRaises(GitHubError):
            client.finish_login(store, "session", state, "code")
        self.assertFalse(t.calls)

    def test_refresh(self):
        t = Transport(token_response())
        app(t).refresh("old-refresh")
        self.assertEqual(t.calls[0][3]["grant_type"], "refresh_token")

    def test_exchange_rejects_nonexpiring(self):
        with self.assertRaises(GitHubError):
            app(Transport({"access_token": "long-lived"})).refresh("old-refresh")

    def test_identity_mismatch(self):
        t = Transport({"id": 2, "login": "other"})
        with self.assertRaisesRegex(GitHubError, "identity"):
            app(t).authorize("user", 1, 7, 8)
        self.assertEqual(len(t.calls), 1)

    def test_repository_not_authorized(self):
        t = Transport({"id": 1, "login": "user"}, installations(), repositories())
        with self.assertRaisesRegex(GitHubError, "not accessible"):
            app(t).issue_scan_token("user", 1, 7, 9)
        self.assertTrue(all(c[0] == "GET" for c in t.calls))

    def test_installation_not_authorized(self):
        with self.assertRaises(GitHubError):
            app(Transport(installations())).repositories("user", 99)

    def test_scoped_token(self):
        t = Transport({"id": 1, "login": "user"}, installations(), repositories(),
                      {"id": 7, "app_id": 42, "suspended_at": None}, scan_response())
        result = app(t).issue_scan_token("user", 1, 7, 8)
        self.assertEqual(result.repository_id, 8)
        self.assertEqual(t.calls[-1][3], {"repository_ids": [8],
                         "permissions": {"contents": "read", "metadata": "read"}})
        self.assertNotIn("installation-token", repr(result))
        self.assertEqual(t.calls[2][2]["Authorization"], "Bearer user")

    def test_suspended_installation(self):
        t = Transport({"id": 1, "login": "user"}, installations(), repositories(),
                      {"id": 7, "app_id": 42, "suspended_at": "now"})
        with self.assertRaisesRegex(GitHubError, "no longer active"):
            app(t).issue_scan_token("user", 1, 7, 8)
        self.assertEqual(len(t.calls), 4)

    def test_unexpected_scope(self):
        result = scan_response()
        result["repositories"].append({"id": 9})
        t = Transport({"id": 1, "login": "user"}, installations(), repositories(),
                      {"id": 7, "app_id": 42, "suspended_at": None}, result)
        with self.assertRaisesRegex(GitHubError, "scope"):
            app(t).issue_scan_token("user", 1, 7, 8)

    def test_permission_restriction(self):
        t = Transport()
        with self.assertRaises(ValueError):
            app(t).issue_scan_token("user", 1, 7, 8, permissions=("administration",))
        self.assertFalse(t.calls)

    def test_discovery_incomplete(self):
        t = Transport({"total_count": 2, "installations": installations()["installations"]})
        with self.assertRaisesRegex(GitHubError, "incomplete"):
            app(t).installations("user")


class WebhookTests(unittest.TestCase):
    def headers(self, body, event="installation_repositories"):
        return {"X-Hub-Signature-256": "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest(),
                "X-GitHub-Delivery": "abcd1234-abcd-1234-abcd-123456789abc",
                "X-GitHub-Event": event}

    def test_signed_removal(self):
        body = b'{"action":"removed","installation":{"id":7},"repositories_removed":[{"id":8}]}'
        delivery = verify_delivery(body, self.headers(body), b"secret")
        self.assertEqual((delivery.installation_id, delivery.repository_ids, delivery.action), (7, (8,), "removed"))

    def test_tampering(self):
        body = b'{"installation":{"id":7}}'
        with self.assertRaisesRegex(GitHubError, "signature"):
            verify_delivery(body + b" ", self.headers(body), b"secret")

    def test_missing_signature(self):
        with self.assertRaises(GitHubError):
            verify_delivery(b"{}", {}, b"secret")

    def test_malformed_payload(self):
        body = b'{"installation":{"id":true}}'
        with self.assertRaisesRegex(GitHubError, "payload"):
            verify_delivery(body, self.headers(body), b"secret")
