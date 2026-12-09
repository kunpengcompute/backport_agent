# -*- coding: utf-8 -*-
"""Unified CLI commands for `pr`: stats."""

import argparse
import logging
from pathlib import Path

from backport_agent.cli.base import BaseCommand, CommandGroup
from backport_agent.cli.formatters import format_json
from backport_agent.core.context import AppContext
from backport_agent.core.errors import EXIT_OK, ValidationError
from backport_agent.services.pr.service import DEFAULT_PR_JOBS, read_pr_urls

LOG = logging.getLogger(__name__)


class PRStatsCommand(BaseCommand):
    name = "stats"
    help = "统计 gitee/gitcode/atomgit PR 的 commit 数量、代码变更行数与 commit 列表"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "input_file",
            metavar="INPUT",
            help="输入文件，每行一个 PR URL（忽略空行和 # 注释行）",
        )
        parser.add_argument(
            "output_file",
            metavar="OUTPUT",
            help="输出文件路径（默认 url|platform|commit_count|lines_changed|error + commits）",
        )
        parser.add_argument(
            "--timeout",
            type=int,
            default=15,
            metavar="SECONDS",
            help="单次 HTTP 请求超时时间（默认 15 秒）",
        )
        parser.add_argument(
            "--commits-only",
            action="store_true",
            help="仅输出 commit 列表（'hash title'），可直接喂给 patch check",
        )
        parser.add_argument(
            "--jobs",
            type=int,
            default=DEFAULT_PR_JOBS,
            metavar="N",
            help=f"并发请求数（默认 {DEFAULT_PR_JOBS}，设为 1 串行，输出严格保持输入顺序）",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        inp = Path(args.input_file)
        out = Path(args.output_file)
        if not inp.is_file():
            raise ValidationError(f"输入文件不存在: {inp}")
        if args.jobs < 1:
            raise ValidationError("--jobs 必须为正整数")

        urls = read_pr_urls(inp)
        if not urls:
            LOG.warning("输入文件中没有有效的 PR URL")
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("", encoding="utf-8")
            if ctx.output_format == "json":
                print(
                    format_json(
                        {"total": 0, "output_file": str(out), "results": []}
                    )
                )
            return EXIT_OK

        LOG.info("读取到 %d 个 PR URL（并发数 jobs=%d）", len(urls), args.jobs)
        results = ctx.facade.pr.fetch_many(urls, timeout=args.timeout, jobs=args.jobs)

        for item in results:
            if item.get("error"):
                LOG.warning(
                    "  %s -> commit=%s, lines=%s, error=%s",
                    item.get("url", ""),
                    item.get("commit_count", -1),
                    item.get("lines_changed", -1),
                    item.get("error", ""),
                )
            else:
                LOG.info(
                    "  %s -> commit=%s, lines=%s",
                    item.get("url", ""),
                    item.get("commit_count", -1),
                    item.get("lines_changed", -1),
                )

        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as handle:
            for item in results:
                if not args.commits_only:
                    handle.write(
                        f"{item.get('url', '')}|{item.get('platform', 'unknown')}|"
                        f"{item.get('commit_count', -1)}|{item.get('lines_changed', -1)}|"
                        f"{item.get('error', '')}\n"
                    )
                commits = item.get("commits", "")
                if commits:
                    handle.write(f"{commits}\n")

        if ctx.output_format == "json":
            print(
                format_json(
                    {
                        "total": len(urls),
                        "output_file": str(out),
                        "commits_only": bool(args.commits_only),
                        "results": results,
                    }
                )
            )
        else:
            LOG.info("结果已保存到 %s", out)
        return EXIT_OK


def build_group() -> CommandGroup:
    return CommandGroup(
        name="pr",
        description="Gitee / GitCode / AtomGit PR 统计与提交列表提取",
        commands=[PRStatsCommand()],
    )
