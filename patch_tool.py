#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
[兼容壳] 补丁管理工具入口，已统一收编至 `python3 backport.py patch <subcommand>`。

保留本文件以兼容既有命令行调用和 Python 函数导入。
"""

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backport_agent.services.patch.parsers import (  # noqa: E402
    is_valid_commit_hash,
    load_check_repos_file,
    parse_check_output_line,
    parse_describe_order,
    parse_input_line,
    parse_oneline_line,
    parse_repo_prefixed_input_line,
)

__all__ = [
    "run_git",
    "get_branch_log_oneline",
    "get_batch_commit_info",
    "parse_oneline_line",
    "is_valid_commit_hash",
    "parse_repo_prefixed_input_line",
    "parse_input_line",
    "parse_check_output_line",
    "parse_describe_order",
    "load_check_repos_file",
    "check_commits",
    "cherry_pick_commits",
    "sync_meta_commits",
    "main",
]

_SUBCOMMANDS = {"check", "cherry-pick", "sync-meta", "rewrite-messages"}


def _service():
    from backport_agent.services.patch.service import PatchService

    return PatchService()


def run_git(
    args: List[str],
    capture: bool = True,
    check: bool = False,
    cwd: Optional[str] = None,
) -> Tuple[int, str, str]:
    from backport_agent.infra.git_client import GitClient

    return GitClient().run(args, capture=capture, check=check, cwd=cwd)


def get_branch_log_oneline(
    cwd: Optional[str] = None,
    long_hash: bool = False,
    branch: Optional[str] = None,
) -> Optional[List[str]]:
    return _service().get_branch_log_oneline(
        cwd=cwd, long_hash=long_hash, branch=branch
    )


def get_batch_commit_info(
    commit_ids: List[str], cwd: Optional[str] = None
) -> Dict[str, Dict[str, Any]]:
    from backport_agent.infra.git_client import GitClient

    return GitClient().get_batch_commit_info(commit_ids, cwd=cwd)


def check_commits(
    input_lines: List[str],
    repo: str = ".",
    branch: Optional[str] = None,
    long_hash: bool = False,
    repos: Optional[List[Dict[str, Any]]] = None,
    sort_results: bool = True,
) -> Dict[str, Any]:
    return _service().check_commits(
        input_lines,
        repo=repo,
        branch=branch,
        long_hash=long_hash,
        repos=repos,
        sort_results=sort_results,
    )


def cherry_pick_commits(
    input_lines: List[str],
    repo: str = ".",
    signoff: bool = True,
    start: int = 1,
) -> Dict[str, Any]:
    return _service().cherry_pick_commits(
        input_lines,
        repo=repo,
        signoff=signoff,
        start=start,
        non_interactive=True,
    )


def sync_meta_commits(
    source_branch: str,
    commit_range: str,
    repo: str = ".",
    dry_run: bool = True,
    backend: str = "auto",
) -> Dict[str, Any]:
    return _service().sync_meta_commits(
        source_branch,
        commit_range,
        repo=repo,
        dry_run=dry_run,
        backend=backend,
    )


def _rewrite_legacy_argv(raw_argv: Sequence[str]) -> List[str]:
    """Translate legacy `patch_tool.py -C REPO -v <subcmd> ...` into unified CLI args."""
    leading_repo: List[str] = []
    leading_flags: List[str] = []
    subcmd: Optional[str] = None
    tail: List[str] = []

    i = 0
    n = len(raw_argv)
    while i < n:
        tok = raw_argv[i]
        if tok in _SUBCOMMANDS:
            subcmd = tok
            tail = list(raw_argv[i + 1 :])
            break
        if tok in ("-C", "--repo") and i + 1 < n:
            leading_repo.extend([tok, raw_argv[i + 1]])
            i += 2
            continue
        if tok.startswith("--repo="):
            leading_repo.append(tok)
            i += 1
            continue
        leading_flags.append(tok)
        i += 1

    if subcmd is None:
        return ["patch"] + list(raw_argv)
    return ["patch"] + leading_flags + [subcmd] + leading_repo + tail


def main(argv: Optional[Sequence[str]] = None) -> int:
    from backport_agent.cli.app import main as unified_main

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    return unified_main(
        _rewrite_legacy_argv(raw_argv),
        prog=Path(sys.argv[0]).name or "patch_tool.py",
    )


if __name__ == "__main__":
    sys.exit(main())
