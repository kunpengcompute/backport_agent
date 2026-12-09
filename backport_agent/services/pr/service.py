# -*- coding: utf-8 -*-
"""PRService with concurrent ThreadPoolExecutor fetching and strict order preservation."""

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from backport_agent.infra.http_client import HttpClient
from backport_agent.services.pr.providers import (
    PRProviderRegistry,
    create_default_pr_registry,
)

LOG = logging.getLogger(__name__)
DEFAULT_PR_JOBS = 4


def read_pr_urls(path: Path) -> List[str]:
    """Read non-empty, non-comment PR URLs from an input file."""
    urls: List[str] = []
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            urls.append(stripped)
    return urls


class PRService:
    """Domain service for collecting PR commit and diff line statistics."""

    def __init__(
        self,
        http: Optional[HttpClient] = None,
        registry: Optional[PRProviderRegistry] = None,
    ) -> None:
        self.http = http or HttpClient()
        self.registry = registry or create_default_pr_registry()

    def detect_platform(self, url: str) -> Optional[str]:
        provider = self.registry.resolve(url)
        return provider.platform_name if provider else None

    def fetch_pr_stats(self, url: str, *, timeout: int = 15) -> Dict[str, Any]:
        """Fetch stats for a single PR URL."""
        provider = self.registry.resolve(url)
        if provider is None:
            return {
                "url": url,
                "platform": "unknown",
                "commit_count": -1,
                "lines_changed": -1,
                "commits": "",
                "error": "unsupported platform",
            }

        parsed = provider.parse_url(url)
        if not parsed:
            return {
                "url": url,
                "platform": provider.platform_name,
                "commit_count": -1,
                "lines_changed": -1,
                "commits": "",
                "error": "failed to parse PR URL",
            }

        owner, repo, pr_num = parsed
        LOG.info("Fetching %s PR: %s/%s#%s", provider.platform_name, owner, repo, pr_num)
        result = provider.fetch_stats(
            self.http,
            owner,
            repo,
            pr_num,
            token=provider.get_token(),
            timeout=timeout,
        )
        result["platform"] = provider.platform_name
        result["url"] = url
        return result

    def fetch_many(
        self,
        urls: Sequence[str],
        *,
        timeout: int = 15,
        jobs: int = DEFAULT_PR_JOBS,
    ) -> List[Dict[str, Any]]:
        """Fetch stats for multiple PR URLs concurrently while preserving input order."""
        clean_urls = [u.strip() for u in urls if u and u.strip()]
        if not clean_urls:
            return []

        worker_count = max(1, min(int(jobs), len(clean_urls)))
        if worker_count == 1:
            return [self.fetch_pr_stats(url, timeout=timeout) for url in clean_urls]

        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            return list(
                executor.map(
                    lambda u: self.fetch_pr_stats(u, timeout=timeout),
                    clean_urls,
                )
            )
