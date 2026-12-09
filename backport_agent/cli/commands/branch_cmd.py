# -*- coding: utf-8 -*-
"""Unified CLI commands for `branch`: common-ancestor (aliases: lca, merge-base)."""

import argparse
import sys
from typing import Dict, List

from backport_agent.cli.base import BaseCommand, CommandGroup
from backport_agent.cli.formatters import format_json, format_table
from backport_agent.core.context import AppContext
from backport_agent.core.errors import EXIT_OK, EXIT_RUNTIME_ERROR
from backport_agent.services.branch.service import DEFAULT_BRANCH_JOBS

BRANCH_TABLE_HEADERS = (
    "分支",
    "目标提交",
    "距公共祖先补丁数",
    "分支独占补丁",
    "是否公共祖先",
)

PAIRWISE_TABLE_HEADERS = (
    "分支 A",
    "分支 B",
    "局部公共祖先",
    "Describe",
    "A 独有补丁",
    "B 独有补丁",
)


class BranchCommonAncestorCommand(BaseCommand):
    name = "common-ancestor"
    aliases = ("lca", "merge-base")
    help = "快速查找多个分支的最近公共祖先，并统计差异补丁数目"
    description = (
        "计算当前或指定仓库中 2 个及以上分支（或 tag/commit 引用）的最近公共祖先（git merge-base --octopus），\n"
        "并输出每个分支距公共祖先的补丁数、分支独占补丁数及去重总差异补丁数。\n"
        "短别名: lca / merge-base"
    )

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "branches",
            nargs="+",
            metavar="BRANCH",
            help="待比较的分支、tag 或 commit 引用（至少 2 个）",
        )
        parser.add_argument(
            "-C", "--repo", default=".", metavar="PATH", help="git 仓库路径（默认当前目录）"
        )
        parser.add_argument(
            "--include-merges",
            action="store_true",
            help="将 merge commit 计入差异提交数（默认 --no-merges，仅统计补丁提交）",
        )
        parser.add_argument(
            "-l", "--long-hash", action="store_true", help="输出 40 位完整 commit hash"
        )
        parser.add_argument(
            "--pairwise",
            action="store_true",
            help="额外输出两两分支组合的局部最近公共祖先与双向差异补丁数",
        )
        parser.add_argument(
            "--jobs",
            type=int,
            default=DEFAULT_BRANCH_JOBS,
            metavar="N",
            help=f"多分支统计并发数（默认 {DEFAULT_BRANCH_JOBS}）",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        report = ctx.facade.branch.analyze_common_ancestor(
            args.branches,
            repo=args.repo or ".",
            include_merges=args.include_merges,
            long_hash=args.long_hash,
            pairwise=args.pairwise,
            jobs=args.jobs,
        )

        if ctx.output_format == "json":
            print(format_json(report.to_dict()))
            return EXIT_OK if report.has_common_ancestor else EXIT_RUNTIME_ERROR

        if not report.has_common_ancestor or report.common_ancestor is None:
            print(
                f"错误: {report.error or '提供的分支之间没有共同祖先'}",
                file=sys.stderr,
            )
            return EXIT_RUNTIME_ERROR

        anc = report.common_ancestor
        desc_part = (
            f" ({anc.git_describe})"
            if anc.git_describe and anc.git_describe not in (anc.commit_id, anc.short_hash)
            else ""
        )
        mode_desc = "全部提交 (含 merge)" if report.include_merges else "仅补丁提交 (--no-merges)"
        print(f"最近公共祖先 (LCA): {anc.commit_id}{desc_part}")
        if anc.title:
            print(f"提交标题: {anc.title}")
        if anc.author:
            print(f"作者: {anc.author}")
        if anc.commit_time:
            print(f"提交时间: {anc.commit_time}")
        if len(report.all_common_ancestors) > 1:
            print(
                f"等优候选祖先 ({len(report.all_common_ancestors)}): "
                + ", ".join(report.all_common_ancestors)
            )
        print(f"统计口径: {mode_desc} | 差异补丁总计(去重): {report.total_divergent_patches}")
        print("")

        rows: List[Dict[str, str]] = [
            {
                "分支": item.branch,
                "目标提交": item.resolved_hash,
                "距公共祖先补丁数": str(item.ahead_patches),
                "分支独占补丁": str(item.unique_patches),
                "是否公共祖先": "Y" if item.is_ancestor else "N",
            }
            for item in report.branches
        ]
        print(format_table(rows, BRANCH_TABLE_HEADERS))

        if report.pairwise:
            print("")
            print("两两分支局部公共祖先与双向差异:")
            pair_rows: List[Dict[str, str]] = [
                {
                    "分支 A": pair.left_branch,
                    "分支 B": pair.right_branch,
                    "局部公共祖先": (
                        pair.common_ancestor_hash if pair.has_common_ancestor else "-"
                    ),
                    "Describe": (
                        pair.common_ancestor_describe or "-"
                        if pair.has_common_ancestor
                        else "无公共祖先"
                    ),
                    "A 独有补丁": (
                        str(pair.left_ahead) if pair.has_common_ancestor else "-"
                    ),
                    "B 独有补丁": (
                        str(pair.right_ahead) if pair.has_common_ancestor else "-"
                    ),
                }
                for pair in report.pairwise
            ]
            print(format_table(pair_rows, PAIRWISE_TABLE_HEADERS))

        return EXIT_OK


def build_group() -> CommandGroup:
    return CommandGroup(
        name="branch",
        description="Git 分支关系分析：多分支最近公共祖先（LCA）定位与差异补丁数目统计",
        commands=[BranchCommonAncestorCommand()],
    )
