# -*- coding: utf-8 -*-
"""PR platform provider strategies (Gitee, GitCode.net, GitCode.com, AtomGit)."""

import json
import logging
import os
import urllib.parse
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple

from backport_agent.infra.http_client import HttpClient

LOG = logging.getLogger(__name__)


def _parse_standard_pr_path(
    url: str,
    allowed_hosts: Tuple[str, ...],
    path_markers: Tuple[str, ...],
) -> Optional[Tuple[str, str, str]]:
    """Extract (owner, repo, pr_num) from a PR/MR URL."""
    try:
        parsed = urllib.parse.urlparse(url.strip())
        netloc = parsed.netloc.lower()
        if not any(host in netloc for host in allowed_hosts):
            return None

        parts = [p for p in parsed.path.rstrip("/").split("/") if p]
        idx = -1
        for i, part in enumerate(parts):
            if part in path_markers:
                idx = i
                break

        if idx < 2 or idx + 1 >= len(parts):
            return None

        owner = parts[0]
        repo = parts[1]
        pr_num = parts[idx + 1]
        if pr_num.isdigit():
            return (owner, repo, pr_num)
        return None
    except Exception:
        return None


class PRProvider(ABC):
    """Strategy interface for fetching PR statistics from a Git hosting platform."""

    platform_name: str = ""
    token_env_var: Optional[str] = None

    @abstractmethod
    def matches(self, url: str) -> bool:
        """Return True if this provider handles the given URL."""

    @abstractmethod
    def parse_url(self, url: str) -> Optional[Tuple[str, str, str]]:
        """Parse URL into (owner, repo, pr_number) or None."""

    def get_token(self) -> Optional[str]:
        if not self.token_env_var:
            return None
        return os.environ.get(self.token_env_var)

    @abstractmethod
    def fetch_stats(
        self,
        http: HttpClient,
        owner: str,
        repo: str,
        pr_num: str,
        *,
        token: Optional[str],
        timeout: int,
    ) -> Dict[str, Any]:
        """Fetch commit_count, lines_changed, commits, and error."""


class RestV5PRProvider(PRProvider):
    """Shared REST API v5 provider used by Gitee, GitCode.com, and AtomGit."""

    def __init__(
        self,
        *,
        platform_name: str,
        host: str,
        api_base: str,
        token_env_var: str,
        use_private_token: bool,
        path_markers: Tuple[str, ...] = ("pulls", "pull"),
    ) -> None:
        self.platform_name = platform_name
        self.host = host.lower()
        self.api_base = api_base.rstrip("/")
        self.token_env_var = token_env_var
        self.use_private_token = use_private_token
        self.path_markers = path_markers

    def matches(self, url: str) -> bool:
        return self.host in url.lower()

    def parse_url(self, url: str) -> Optional[Tuple[str, str, str]]:
        return _parse_standard_pr_path(url, (self.host,), self.path_markers)

    def fetch_stats(
        self,
        http: HttpClient,
        owner: str,
        repo: str,
        pr_num: str,
        *,
        token: Optional[str],
        timeout: int,
    ) -> Dict[str, Any]:
        commits_url = f"{self.api_base}/{owner}/{repo}/pulls/{pr_num}/commits"
        ok, commits_data, err = http.fetch_all_pages(
            commits_url,
            token=token,
            timeout=timeout,
            use_private_token=self.use_private_token,
        )
        if not ok:
            return {
                "commit_count": -1,
                "lines_changed": -1,
                "commits": "",
                "error": f"commits {err}",
            }

        commit_lines: List[str] = []
        for item in commits_data:
            sha = item.get("sha", "")
            title = ""
            if "commit" in item and isinstance(item["commit"], dict):
                title = item["commit"].get("message", "")
            title = title.split("\n")[0] if title else ""
            commit_lines.append(f"{sha} {title}")
        commit_lines.reverse()  # API returns newest->oldest; normalize to oldest->newest

        files_url = f"{self.api_base}/{owner}/{repo}/pulls/{pr_num}/files"
        ok_f, files_data, _ = http.fetch_all_pages(
            files_url,
            token=token,
            timeout=timeout,
            use_private_token=self.use_private_token,
        )
        lines_changed = 0
        if ok_f:
            for file_item in files_data:
                additions = int(file_item.get("additions", 0) or 0)
                deletions = int(file_item.get("deletions", 0) or 0)
                lines_changed += additions + deletions
        else:
            LOG.debug("%s files API failed for %s/%s#%s", self.platform_name, owner, repo, pr_num)

        return {
            "commit_count": len(commits_data),
            "lines_changed": lines_changed,
            "commits": "\n".join(commit_lines),
            "error": "",
        }


class GitLabV4PRProvider(PRProvider):
    """GitLab v4 style MR provider used by gitcode.net."""

    platform_name = "gitcode"
    token_env_var = "GITCODE_TOKEN"

    def __init__(
        self,
        *,
        host: str = "gitcode.net",
        api_base: str = "https://gitcode.net/api/v4",
    ) -> None:
        self.host = host.lower()
        self.api_base = api_base.rstrip("/")

    def matches(self, url: str) -> bool:
        return self.host in url.lower()

    def parse_url(self, url: str) -> Optional[Tuple[str, str, str]]:
        return _parse_standard_pr_path(
            url, (self.host,), ("merge_requests", "pulls", "pull")
        )

    def fetch_stats(
        self,
        http: HttpClient,
        owner: str,
        repo: str,
        pr_num: str,
        *,
        token: Optional[str],
        timeout: int,
    ) -> Dict[str, Any]:
        proj_id = urllib.parse.quote(f"{owner}/{repo}", safe="")
        commits_url = (
            f"{self.api_base}/projects/{proj_id}/merge_requests/{pr_num}/commits"
        )
        ok, commits_data, err = http.fetch_all_pages(
            commits_url,
            token=token,
            timeout=timeout,
            use_private_token=False,
        )
        if not ok:
            return {
                "commit_count": -1,
                "lines_changed": -1,
                "commits": "",
                "error": f"commits {err}",
            }

        commit_lines: List[str] = []
        for item in commits_data:
            commit_id = item.get("id", "")
            title = item.get("title", "") or item.get("message", "")
            title = title.split("\n")[0] if title else ""
            commit_lines.append(f"{commit_id} {title}")
        commit_lines.reverse()

        changes_url = (
            f"{self.api_base}/projects/{proj_id}/merge_requests/{pr_num}/changes"
        )
        status, body = http.get(
            changes_url, token=token, timeout=timeout, use_private_token=True
        )
        lines_changed = 0
        if status == 200:
            try:
                changes_data = json.loads(body)
                if isinstance(changes_data, dict):
                    if "stats" in changes_data and isinstance(changes_data["stats"], dict):
                        stats = changes_data["stats"]
                        lines_changed = int(stats.get("additions", 0) or 0) + int(
                            stats.get("deletions", 0) or 0
                        )
                    else:
                        changes = changes_data.get("changes", {})
                        diffs = (
                            changes.get("diffs", [])
                            if isinstance(changes, dict)
                            else (changes if isinstance(changes, list) else [])
                        )
                        lines_changed = len(diffs)
                elif isinstance(changes_data, list):
                    lines_changed = len(changes_data)
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                pass
        else:
            LOG.debug("gitcode changes API failed: status=%s", status)

        commit_count = len(commits_data)
        return {
            "commit_count": commit_count,
            "lines_changed": lines_changed,
            "commits": "\n".join(commit_lines),
            "error": "" if commit_count >= 0 else "unknown",
        }


class PRProviderRegistry:
    """Registry of PR providers supporting open-closed extension."""

    def __init__(self, providers: Optional[List[PRProvider]] = None) -> None:
        self._providers: List[PRProvider] = list(providers) if providers is not None else []

    def register(self, provider: PRProvider) -> None:
        self._providers.append(provider)

    def resolve(self, url: str) -> Optional[PRProvider]:
        for provider in self._providers:
            if provider.matches(url):
                return provider
        return None

    @property
    def providers(self) -> List[PRProvider]:
        return list(self._providers)


def create_default_pr_registry() -> PRProviderRegistry:
    """Create the default registry with Gitee, GitCode.net, GitCode.com, and AtomGit."""
    registry = PRProviderRegistry()
    registry.register(
        RestV5PRProvider(
            platform_name="gitee",
            host="gitee.com",
            api_base="https://gitee.com/api/v5/repos",
            token_env_var="GITEE_TOKEN",
            use_private_token=False,
        )
    )
    registry.register(GitLabV4PRProvider())
    registry.register(
        RestV5PRProvider(
            platform_name="gitcode_com",
            host="gitcode.com",
            api_base="https://gitcode.com/api/v5/repos",
            token_env_var="GITCODE_TOKEN",
            use_private_token=True,
            path_markers=("merge_requests", "pulls", "pull"),
        )
    )
    registry.register(
        RestV5PRProvider(
            platform_name="atomgit",
            host="atomgit.com",
            api_base="https://atomgit.com/api/v5/repos",
            token_env_var="GITCODE_TOKEN",
            use_private_token=True,
        )
    )
    return registry
