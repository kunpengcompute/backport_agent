#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
[DEPRECATED] 补丁/PR/文件检查工具 MCP Server（过渡兼容层，已冻结新功能开发）。

本 MCP Server 已被标记为废弃（DEPRECATED）。请优先迁移至统一 CLI 与项目 Skill：
  - 免安装统一 CLI：python3 backport.py --format json <group> <subcommand> ...
  - 项目 Skill：.agents/skills/backport-cli/SKILL.md

保留本文件仅用于平滑过渡，内部直接转发至 BackportFacade。
"""

import argparse
import json
import sys
import warnings
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backport_agent.services.facade import BackportFacade  # noqa: E402

DEPRECATION_NOTICE = (
    "[DEPRECATED] mcp_server.py 已废弃并冻结新工具开发，仅保留过渡兼容。"
    "请优先使用统一 CLI（python3 backport.py --format json ...）"
    "与项目 Skill（.agents/skills/backport-cli/SKILL.md）。"
)

_facade = BackportFacade()

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:  # pragma: no cover - optional dependency
    FastMCP = None  # type: ignore[assignment]


def _check_impl(
    commits: list[str],
    repo: str = ".",
    branch: Optional[str] = None,
    long_hash: bool = False,
    repos: Optional[list[dict]] = None,
) -> str:
    result = _facade.patch.check_commits(
        commits, repo=repo, branch=branch, long_hash=long_hash, repos=repos
    )
    return json.dumps(result, ensure_ascii=False, indent=2)


def _cherry_pick_impl(
    commits: list[str],
    repo: str = ".",
    signoff: bool = True,
    start: int = 1,
) -> str:
    result = _facade.patch.cherry_pick_commits(
        commits, repo=repo, signoff=signoff, start=start, non_interactive=True
    )
    return json.dumps(result, ensure_ascii=False, indent=2)


def _sync_meta_impl(
    source_branch: str,
    commit_range: str,
    repo: str = ".",
    dry_run: bool = True,
    backend: str = "auto",
) -> str:
    result = _facade.patch.sync_meta_commits(
        source_branch, commit_range, repo=repo, dry_run=dry_run, backend=backend
    )
    return json.dumps(result, ensure_ascii=False, indent=2)


def _pr_stats_impl(urls: list[str], timeout: int = 15) -> str:
    clean_urls = [url.strip() for url in urls if url and url.strip()]
    results = _facade.pr.fetch_many(clean_urls, timeout=timeout)
    return json.dumps(
        {"total": len(clean_urls), "results": results},
        ensure_ascii=False,
        indent=2,
    )


def _file_check_impl(
    names: list[str], roots: Optional[list[str]] = None
) -> str:
    report = _facade.file_check.check_files(names, roots=roots)
    return json.dumps(report.to_dict(), ensure_ascii=False, indent=2)


def _excel_export_commits_impl(
    input_file: str, output_file: Optional[str] = None
) -> str:
    input_path = Path(input_file)
    try:
        if output_file:
            output_path = Path(output_file)
            stats = _facade.excel.export_commits(input_path, output_path)
            commits = output_path.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
            result: dict[str, Any] = {
                "output_file": str(output_path),
                "commits": commits,
                "stats": stats,
            }
        else:
            result = _facade.excel.collect_commits(input_path)
    except Exception as exc:
        result = {"error": str(exc)}
    return json.dumps(result, ensure_ascii=False, indent=2)


if FastMCP is not None:
    mcp: Any = FastMCP(
        "backport-agent",
        instructions=(
            "[DEPRECATED] 该 MCP Server 已废弃，仅保留过渡兼容。"
            "新工作流请优先通过统一 CLI（python3 backport.py --format json ...）"
            "及 .agents/skills/backport-cli/SKILL.md 调用。"
        ),
    )

    check = mcp.tool()(_check_impl)
    cherry_pick = mcp.tool()(_cherry_pick_impl)
    sync_meta = mcp.tool()(_sync_meta_impl)
    pr_stats = mcp.tool()(_pr_stats_impl)
    file_check = mcp.tool()(_file_check_impl)
    excel_export_commits = mcp.tool()(_excel_export_commits_impl)
else:
    mcp = None
    check = _check_impl
    cherry_pick = _cherry_pick_impl
    sync_meta = _sync_meta_impl
    pr_stats = _pr_stats_impl
    file_check = _file_check_impl
    excel_export_commits = _excel_export_commits_impl


def emit_deprecation_warning() -> None:
    warnings.warn(DEPRECATION_NOTICE, DeprecationWarning, stacklevel=2)
    print(DEPRECATION_NOTICE, file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "[DEPRECATED] backport-agent MCP Server（已废弃，请迁移至 "
            "`python3 backport.py --format json` 与 .agents/skills/backport-cli/SKILL.md）"
        ),
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "http"],
        default="stdio",
        help="传输方式（默认 stdio）",
    )
    parser.add_argument("--port", type=int, default=8000, help="HTTP/SSE 端口")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP/SSE 监听地址")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    emit_deprecation_warning()

    if mcp is None:
        print(
            "错误: 缺少可选依赖 mcp（请使用 .venv/bin/python 或迁移至免安装 `python3 backport.py`）",
            file=sys.stderr,
        )
        return 1

    if args.transport != "stdio":
        mcp.settings.host = args.host
        mcp.settings.port = args.port

    transport_map = {"http": "streamable-http", "sse": "sse", "stdio": "stdio"}
    mcp.run(transport=transport_map[args.transport])
    return 0


if __name__ == "__main__":
    sys.exit(main())
