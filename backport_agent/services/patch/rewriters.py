# -*- coding: utf-8 -*-
"""History rewriter strategy pattern for sync-meta (git-filter-repo & filter-branch)."""

import shlex
from abc import ABC, abstractmethod
from typing import Dict, Optional, Tuple

from backport_agent.core.errors import DependencyError, ValidationError
from backport_agent.infra.git_client import GitClient


def build_filter_repo_callback(
    commit_to_meta: Dict[str, Dict[str, str]],
    raw_dates: Dict[str, str],
) -> str:
    """Build Python callback snippet for `git filter-repo --commit-callback`."""
    lines = ["m = {"]
    for commit_hash, meta in commit_to_meta.items():
        src_hash = meta["hash"]
        raw_ad = raw_dates.get(src_hash, meta["ad"])
        key = commit_hash.encode("utf-8")
        name = meta["an"].encode("utf-8")
        email = meta["ae"].encode("utf-8")
        date = raw_ad.encode("utf-8")
        lines.append(f"  {key!r}: ({name!r}, {email!r}, {date!r}),")
    lines.append("}")
    lines.append("if commit.original_id in m:")
    lines.append("  n, e, d = m[commit.original_id]")
    lines.append("  commit.author_name = n")
    lines.append("  commit.author_email = e")
    lines.append("  commit.author_date = d")
    return "\n".join(lines)


class HistoryRewriter(ABC):
    """Strategy interface for applying author metadata rewrites."""

    name: str = ""

    def __init__(self, git: GitClient) -> None:
        self.git = git

    @abstractmethod
    def apply(
        self,
        commit_to_meta: Dict[str, Dict[str, str]],
        commit_range: str,
        cwd: str,
        *,
        capture: bool = True,
    ) -> Tuple[int, str]:
        """Apply author metadata changes and return (returncode, stderr)."""


class FilterRepoRewriter(HistoryRewriter):
    """History rewriter backed by `git filter-repo`."""

    name = "filter-repo"

    def apply(
        self,
        commit_to_meta: Dict[str, Dict[str, str]],
        commit_range: str,
        cwd: str,
        *,
        capture: bool = True,
    ) -> Tuple[int, str]:
        src_hashes = [meta["hash"] for meta in commit_to_meta.values()]
        raw_dates = self.git.get_raw_author_dates(src_hashes, cwd=cwd)
        callback = build_filter_repo_callback(commit_to_meta, raw_dates)
        code, _, err = self.git.run(
            [
                "filter-repo",
                "--force",
                "--partial",
                "--refs",
                commit_range,
                "--commit-callback",
                callback,
            ],
            cwd=cwd,
            capture=capture,
        )
        return code, err


class FilterBranchRewriter(HistoryRewriter):
    """History rewriter backed by built-in `git filter-branch`."""

    name = "filter-branch"

    def apply(
        self,
        commit_to_meta: Dict[str, Dict[str, str]],
        commit_range: str,
        cwd: str,
        *,
        capture: bool = True,
    ) -> Tuple[int, str]:
        lines = ['case "$GIT_COMMIT" in']
        for commit, meta in commit_to_meta.items():
            lines.append(f"  {commit})")
            lines.append(f"    export GIT_AUTHOR_NAME={shlex.quote(meta['an'])}")
            lines.append(f"    export GIT_AUTHOR_EMAIL={shlex.quote(meta['ae'])}")
            lines.append(f"    export GIT_AUTHOR_DATE={shlex.quote(meta['ad'])}")
            lines.append("    ;;")
        lines.append("esac")
        env_filter = "\n".join(lines)
        code, _, err = self.git.run(
            ["filter-branch", "-f", "--env-filter", env_filter, commit_range],
            cwd=cwd,
            capture=capture,
        )
        return code, err


class RewriterFactory:
    """Resolves backend choice ('auto', 'filter-repo', 'filter-branch') into a strategy."""

    def __init__(self, git: GitClient) -> None:
        self.git = git

    def resolve_name(self, backend: str, cwd: Optional[str] = None) -> str:
        if backend == "filter-repo":
            if not self.git.has_filter_repo(cwd):
                raise DependencyError(
                    "git-filter-repo 未安装。"
                    "请通过 'pip install git-filter-repo' 安装，"
                    "或使用 --backend filter-branch 回退到 git filter-branch。"
                )
            return "filter-repo"
        if backend == "filter-branch":
            return "filter-branch"
        if backend == "auto":
            return "filter-repo" if self.git.has_filter_repo(cwd) else "filter-branch"
        raise ValidationError(f"不支持的历史改写后端: {backend}")

    def create(self, backend: str, cwd: Optional[str] = None) -> HistoryRewriter:
        resolved = self.resolve_name(backend, cwd=cwd)
        if resolved == "filter-repo":
            return FilterRepoRewriter(self.git)
        return FilterBranchRewriter(self.git)
