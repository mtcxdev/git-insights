import json
import unittest

from git_insights.github import GitHubClient, GitHubError, Response, repository_path


def response(data, status=200, headers=None):
    return Response(status, headers or {}, json.dumps(data).encode())


def repo_info(id=5):
    return {"id":id,"full_name":"owner/repo","private":True,"default_branch":"main",
            "archived":False,"size":123,"created_at":"2026-01-01","pushed_at":None}


def item(id=1, **extra):
    return {"id": id, "number": id, "state": "open", "created_at": "2026-01-01T00:00:00Z",
            "closed_at": None, **extra}


class Fake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append((url, headers, timeout))
        return self.responses.pop(0)


class GitHubTests(unittest.TestCase):
    def test_repository(self):
        fake = Fake(response({"id": 5, "full_name": "owner/repo", "private": True,
                              "default_branch": "main", "archived": False, "size": 123,
                              "created_at": "2026-01-01", "pushed_at": None}))
        result = GitHubClient("example-token", transport=fake).repository("owner", "repo")
        self.assertTrue(result.private)
        self.assertEqual(result.size_kib, 123)
        self.assertEqual(fake.calls[0][1]["Authorization"], "Bearer example-token")

    def test_public_no_auth(self):
        fake = Fake(response({"Python": 20}))
        self.assertEqual(GitHubClient(transport=fake).languages("owner", "repo"), {"Python": 20})
        self.assertNotIn("Authorization", fake.calls[0][1])

    def test_pagination(self):
        next_url = "https://api.github.com/repositories/5/pulls?page=2"
        fake = Fake(response([item(1)], headers={"Link": f'<{next_url}>; rel="next"'}),
                    response(repo_info()), response([item(2)]))
        result = list(GitHubClient(transport=fake).pull_requests("owner", "repo"))
        self.assertEqual([x.id for x in result], [1, 2])
        self.assertEqual(fake.calls[2][0], next_url)

    def test_numeric_pagination_cannot_change_repository(self):
        next_url = "https://api.github.com/repositories/99/pulls?page=2"
        fake = Fake(response([item(1)],headers={"Link":f'<{next_url}>; rel="next"'}),
                    response(repo_info(5)))
        with self.assertRaisesRegex(GitHubError,"pagination repository"):
            list(GitHubClient("token",transport=fake).pull_requests("owner","repo"))
        self.assertEqual(len(fake.calls),2)
        self.assertNotIn(next_url,[call[0] for call in fake.calls])

    def test_issue_excludes_pull_requests(self):
        fake = Fake(response([item(1), item(2, pull_request={})]))
        self.assertEqual([x.id for x in GitHubClient(transport=fake).issues("owner", "repo")], [1])

    def test_workflow_envelope(self):
        fake = Fake(response({"workflow_runs": [{"id": 2, "workflow_id": 9,
                    "status": "completed", "conclusion": "success", "created_at": "a",
                    "updated_at": "b", "run_started_at": None}]}))
        self.assertEqual(list(GitHubClient(transport=fake).workflow_runs("owner", "repo"))[0].workflow_id, 9)

    def test_cross_origin_pagination_blocked(self):
        fake = Fake(response([item()], headers={"Link": '<https://evil.test/repos/owner/repo/pulls>; rel="next"'}))
        with self.assertRaises(GitHubError):
            list(GitHubClient("token", transport=fake).pull_requests("owner", "repo"))
        self.assertEqual(len(fake.calls), 1)

    def test_wrong_endpoint_pagination_blocked(self):
        fake = Fake(response([], headers={"Link": '<https://api.github.com/repos/other/repo/issues>; rel="next"'}))
        with self.assertRaises(GitHubError):
            list(GitHubClient(transport=fake).issues("owner", "repo"))
        self.assertEqual(len(fake.calls), 1)

    def test_page_limit_explicit(self):
        fake = Fake(response([], headers={"Link": '<https://api.github.com/repos/owner/repo/issues?page=2>; rel="next"'}))
        with self.assertRaisesRegex(GitHubError, "pagination limit"):
            list(GitHubClient(max_pages=1, transport=fake).issues("owner", "repo"))

    def test_rate_limit_retry_after(self):
        waits = []
        fake = Fake(response({}, 429, {"Retry-After": "2"}), response({"Python": 1}))
        self.assertEqual(GitHubClient(transport=fake, sleep=waits.append).languages("owner", "repo"), {"Python": 1})
        self.assertEqual(waits, [2])

    def test_primary_limit_defers(self):
        fake = Fake(response({}, 403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "200"}))
        with self.assertRaises(GitHubError) as caught:
            GitHubClient(transport=fake, clock=lambda: 100).languages("owner", "repo")
        self.assertEqual(caught.exception.retry_after, 101)

    def test_secondary_without_header_defers(self):
        fake = Fake(response({"message": "secondary rate limit"}, 403))
        with self.assertRaises(GitHubError) as caught:
            GitHubClient(transport=fake).languages("owner", "repo")
        self.assertEqual(caught.exception.retry_after, 60)

    def test_permission_denial_not_retried(self):
        fake = Fake(response({"message": "private secret"}, 403))
        with self.assertRaises(GitHubError) as caught:
            GitHubClient(transport=fake).languages("owner", "repo")
        self.assertEqual(caught.exception.status, 403)
        self.assertNotIn("private secret", str(caught.exception))
        self.assertEqual(len(fake.calls), 1)

    def test_server_retry_bounded(self):
        fake = Fake(response({}, 503), response({}, 503))
        waits = []
        with self.assertRaises(GitHubError):
            GitHubClient(transport=fake, sleep=waits.append, max_retries=1).languages("owner", "repo")
        self.assertEqual(waits, [1])

    def test_malformed_payload(self):
        fake = Fake(response({"id": True}))
        with self.assertRaises(GitHubError):
            GitHubClient(transport=fake).repository("owner", "repo")

    def test_names_and_credentials_validated(self):
        for owner in ("../", "a/b", "a?b", ".."):
            with self.assertRaises(ValueError):
                repository_path(owner, "repo")
        with self.assertRaises(ValueError):
            GitHubClient("token\ninjection")

    def test_redirect_denied(self):
        fake = Fake(response({}, 302, {"Location": "https://evil.test"}))
        with self.assertRaises(GitHubError):
            GitHubClient(transport=fake).repository("owner", "repo")
        self.assertEqual(len(fake.calls), 1)
