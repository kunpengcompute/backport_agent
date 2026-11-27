# -*- coding: utf-8 -*-
"""Offline tests for PRService: 4 platforms, pagination, concurrent order, and OCP extension."""

import json
import time
import unittest
from typing import Dict, Optional, Tuple

from backport_agent.infra.http_client import HttpClient
from backport_agent.services.pr.providers import (
    PRProvider,
    create_default_pr_registry,
)
from backport_agent.services.pr.service import PRService


class FakeHttpClient(HttpClient):
    def __init__(self, responses: Dict[str, Tuple[int, str]], delays: Optional[Dict[str, float]] = None) -> None:
        super().__init__()
        self.responses = responses
        self.delays = delays or {}

    def get(
        self,
        url: str,
        *,
        token: Optional[str] = None,
        timeout: int = 15,
        use_private_token: bool = False,
    ) -> Tuple[int, str]:
        for pattern, delay in self.delays.items():
            if pattern in url:
                time.sleep(delay)
        if url in self.responses:
            return self.responses[url]
        return (404, '{"message":"not found"}')


class DummyGitHubProvider(PRProvider):
    """Custom provider verifying Open-Closed Principle extensibility."""

    platform_name = "github_custom"

    def matches(self, url: str) -> bool:
        return "github.example.test" in url.lower()

    def parse_url(self, url: str) -> Optional[Tuple[str, str, str]]:
        return ("org", "repo", "42")

    def fetch_stats(self, http, owner, repo, pr_num, *, token, timeout):
        return {
            "commit_count": 3,
            "lines_changed": 99,
            "commits": "deadbeef0000 custom commit",
            "error": "",
        }


class TestPRService(unittest.TestCase):
    def test_four_platforms_pagination_and_concurrent_order(self) -> None:
        responses = {
            # Gitee (2 commits reversed -> oldest first)
            "https://gitee.com/api/v5/repos/o1/r1/pulls/1/commits?per_page=100&page=1": (
                200,
                json.dumps(
                    [
                        {"sha": "bbb222", "commit": {"message": "second\nbody"}},
                        {"sha": "aaa111", "commit": {"message": "first"}},
                    ]
                ),
            ),
            "https://gitee.com/api/v5/repos/o1/r1/pulls/1/files?per_page=100&page=1": (
                200,
                json.dumps([{"additions": 10, "deletions": 5}]),
            ),
            # GitCode.net (GitLab v4)
            "https://gitcode.net/api/v4/projects/o2%2Fr2/merge_requests/2/commits?per_page=100&page=1": (
                200,
                json.dumps([{"id": "ccc333", "title": "gitlab commit"}]),
            ),
            "https://gitcode.net/api/v4/projects/o2%2Fr2/merge_requests/2/changes": (
                200,
                json.dumps({"stats": {"additions": 7, "deletions": 3}}),
            ),
            # GitCode.com (REST v5)
            "https://gitcode.com/api/v5/repos/o3/r3/pulls/3/commits?per_page=100&page=1": (
                200,
                json.dumps([{"sha": "ddd444", "commit": {"message": "gitcode com"}}]),
            ),
            "https://gitcode.com/api/v5/repos/o3/r3/pulls/3/files?per_page=100&page=1": (
                200,
                json.dumps([{"additions": 4, "deletions": 1}]),
            ),
            # AtomGit (REST v5)
            "https://atomgit.com/api/v5/repos/o4/r4/pulls/4/commits?per_page=100&page=1": (
                200,
                json.dumps([{"sha": "eee555", "commit": {"message": "atomgit msg"}}]),
            ),
            "https://atomgit.com/api/v5/repos/o4/r4/pulls/4/files?per_page=100&page=1": (
                200,
                json.dumps([{"additions": 20, "deletions": 2}]),
            ),
        }
        # Deliberately delay the first URL longer than the last to verify strict order preservation
        delays = {"gitee.com": 0.05, "gitcode.net": 0.03, "gitcode.com": 0.01}
        fake_http = FakeHttpClient(responses, delays=delays)
        svc = PRService(http=fake_http)

        urls = [
            "https://gitee.com/o1/r1/pulls/1",
            "https://gitcode.net/o2/r2/-/merge_requests/2",
            "https://gitcode.com/o3/r3/pull/3",
            "https://atomgit.com/o4/r4/pull/4",
            "https://unsupported.example/a/b/1",
        ]
        results = svc.fetch_many(urls, jobs=4)
        self.assertEqual([r["url"] for r in results], urls)
        self.assertEqual(
            [r["platform"] for r in results],
            ["gitee", "gitcode", "gitcode_com", "atomgit", "unknown"],
        )
        self.assertEqual(results[0]["commits"], "aaa111 first\nbbb222 second")
        self.assertEqual(results[0]["lines_changed"], 15)
        self.assertEqual(results[1]["lines_changed"], 10)
        self.assertEqual(results[2]["lines_changed"], 5)
        self.assertEqual(results[3]["lines_changed"], 22)
        self.assertEqual(results[4]["error"], "unsupported platform")

    def test_custom_provider_extension(self) -> None:
        registry = create_default_pr_registry()
        registry.register(DummyGitHubProvider())
        svc = PRService(http=FakeHttpClient({}), registry=registry)
        res = svc.fetch_pr_stats("https://github.example.test/org/repo/pull/42")
        self.assertEqual(res["platform"], "github_custom")
        self.assertEqual(res["commit_count"], 3)
        self.assertEqual(res["lines_changed"], 99)


if __name__ == "__main__":
    unittest.main()
