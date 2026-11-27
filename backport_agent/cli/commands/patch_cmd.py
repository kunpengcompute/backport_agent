# -*- coding: utf-8 -*-
"""Unified CLI commands for `patch`: check, cherry-pick, sync-meta, rewrite-messages."""

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import List, Optional, Set

from backport_agent.cli.base import BaseCommand, CommandGroup
from backport_agent.cli.formatters import (
    format_check_line,
    format_json,
    format_rewrite_item,
    format_rewrite_summary,
)
from backport_agent.core.context import AppContext
from backport_agent.core.errors import (
    EXIT_CONFLICT,
    EXIT_OK,
    EXIT_RUNTIME_ERROR,
    ValidationError,
)
from backport_agent.services.patch.message_rewriter import (
    ANBZ_LINE,
    DOWNSTREAM_TITLE_PREFIX,
    SIGNOFF_LINE,
    VENDOR_FORMATS,
)
from backport_agent.services.patch.parsers import (
    load_check_repos_file,
    parse_check_input_entries,
)

LOG = logging.getLogger(__name__)


class PatchCheckCommand(BaseCommand):
    name = "check"
    help = "检查 commit 是否已合入目标分支（支持单仓/多仓、title/hash+title/hash）"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "input_file",
            metavar="INPUT",
            help="输入文件，每行格式: 'title'、'hash title' 或 'hash'（>=10位 hex）",
        )
        parser.add_argument(
            "output_file",
            metavar="OUTPUT",
            help="输出报告文件路径（默认 6 列，--include-repo 为 7 列）",
        )
        parser.add_argument(
            "-C", "--repo", default=".", metavar="PATH", help="git 仓库路径（默认当前目录）"
        )
        parser.add_argument(
            "-b", "--branch", default=None, metavar="BRANCH", help="目标分支/引用（默认当前分支）"
        )
        parser.add_argument(
            "-l", "--long-hash", action="store_true", help="输出 40 位完整 hash"
        )
        parser.add_argument(
            "--repos-file",
            default=None,
            metavar="JSON",
            help="多仓库查询配置 JSON 数组文件",
        )
        parser.add_argument(
            "--include-repo",
            action="store_true",
            help="输出扩展 7 列并在 commit_id 前增加仓库名（勿喂给 cherry-pick）",
        )
        parser.add_argument(
            "--no-sort",
            action="store_true",
            help="保持输入顺序，不按 git describe 合入序排序",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        inp = Path(args.input_file)
        out = Path(args.output_file)
        if not inp.is_file():
            raise ValidationError(f"输入文件不存在: {inp}")

        repos_config = None
        if args.repos_file:
            try:
                repos_config = load_check_repos_file(args.repos_file)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                raise ValidationError(
                    f"无法读取多仓库配置 '{args.repos_file}': {exc}"
                ) from exc

        repo_names = {str(r["name"]) for r in repos_config} if repos_config else set()
        input_lines: List[str] = []
        seen_lines: Set[str] = set()
        duplicates_removed = 0
        with inp.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped:
                    continue
                if stripped in seen_lines:
                    duplicates_removed += 1
                    continue
                seen_lines.add(stripped)
                input_lines.append(stripped)

        if duplicates_removed > 0:
            LOG.info("检测到并去除了 %d 条重复的输入行", duplicates_removed)

        parsed_entries = parse_check_input_entries(input_lines, repo_names)
        n_with_hash = sum(1 for e in parsed_entries if e.get("hash"))
        n_with_repo = sum(1 for e in parsed_entries if e.get("repo"))
        LOG.info(
            "读取 %d 条输入（含 hash: %d, 纯 title: %d, 指定仓库: %d）",
            len(parsed_entries),
            n_with_hash,
            len(parsed_entries) - n_with_hash,
            n_with_repo,
        )

        result = ctx.facade.patch.check_commits(
            input_lines,
            repo=args.repo or ".",
            branch=args.branch,
            long_hash=args.long_hash,
            repos=repos_config,
            sort_results=not args.no_sort,
        )

        for repo_error in result.get("repo_errors", []):
            LOG.warning(
                "跳过仓库 %s (%s) branch=%s: %s",
                repo_error.get("repo", ""),
                repo_error.get("path", ""),
                repo_error.get("branch", "") or "<current>",
                repo_error.get("error", ""),
            )

        if result.get("error"):
            if ctx.output_format == "json":
                print(format_json(result))
            else:
                LOG.error("%s", result["error"])
            return EXIT_RUNTIME_ERROR

        results = result.get("results", [])
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as handle:
            for row in results:
                handle.write(
                    format_check_line(row, include_repo=args.include_repo) + "\n"
                )

        if ctx.output_format == "json":
            payload = dict(result)
            payload["output_file"] = str(out)
            payload["duplicates_removed"] = duplicates_removed
            print(format_json(payload))
        else:
            order_desc = "保持输入顺序" if args.no_sort else "优先按 describe 合入序排序"
            LOG.info(
                "检查完成: total=%d, matched=%d, unmatched=%d，结果已保存到 %s（%s）",
                result.get("total", 0),
                result.get("matched", 0),
                result.get("unmatched", 0),
                out,
                order_desc,
            )
        return EXIT_OK


class PatchCherryPickCommand(BaseCommand):
    name = "cherry-pick"
    help = "从补丁列表批量执行 cherry-pick（兼容 check 5/6 列输出）"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "patch_file",
            metavar="PATCH_FILE",
            help="补丁文件，支持 'hash [title]' 或 check 输出格式（status=N 自动跳过）",
        )
        parser.add_argument(
            "start",
            nargs="?",
            default="1",
            metavar="START",
            help="从第几个有效提交开始（1-based，默认 1）",
        )
        parser.add_argument(
            "-C", "--repo", default=".", metavar="PATH", help="git 仓库路径（默认当前目录）"
        )
        parser.add_argument(
            "-o", "--output", dest="log_file", default=None, metavar="FILE",
            help="将处理结果写入文件（每行: 状态|hash|描述）",
        )
        parser.add_argument(
            "-n", "--no-signoff", action="store_true", help="不使用 git cherry-pick --signoff"
        )
        parser.add_argument(
            "--non-interactive",
            action="store_true",
            help="非交互模式：遇冲突自动 abort 并以退出码 3 停止（推荐用于自动化/Skill）",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        patch_file = Path(args.patch_file)
        if not patch_file.is_file():
            raise ValidationError(f"补丁文件不存在: {patch_file}")

        try:
            start = max(1, int(args.start))
        except ValueError as exc:
            raise ValidationError(f"起始序号须为正整数: {args.start}") from exc

        with patch_file.open("r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()

        # In --format json mode, default to non-interactive to guarantee clean stdout & non-blocking CI.
        non_interactive = args.non_interactive or (ctx.output_format == "json")

        def _interactive_prompt(
            commit_hash: str, title: str, processed: int, total: int
        ) -> bool:
            LOG.info("✗ 冲突: %s %s", commit_hash, title)
            LOG.info(
                "请解决冲突后按 Enter 继续（将执行 git cherry-pick --continue），当前进度: %d/%d",
                processed,
                total,
            )
            try:
                input("按 Enter 继续...")
                return True
            except (EOFError, KeyboardInterrupt):
                return False

        log_path = Path(args.log_file) if args.log_file else None
        result = ctx.facade.patch.cherry_pick_commits(
            lines,
            repo=args.repo or ".",
            signoff=not args.no_signoff,
            start=start,
            non_interactive=non_interactive,
            log_file=log_path,
            conflict_prompt=None if non_interactive else _interactive_prompt,
        )

        if ctx.output_format == "json":
            print(format_json(result))
        else:
            if result["conflict"]:
                LOG.error(
                    "✗ 冲突暂停: %s (%s)",
                    result["conflict"]["hash"],
                    result["conflict"].get("message", ""),
                )
            else:
                LOG.info(
                    "✓ 本轮完成: succeeded=%d, processed=%d/%d, skipped_invalid=%d, skipped_not_merged=%d",
                    result["succeeded"],
                    result["processed"],
                    result["total_valid"],
                    result["skipped_invalid"],
                    result["skipped_not_merged"],
                )

        if result["conflict"]:
            return EXIT_CONFLICT if non_interactive else EXIT_RUNTIME_ERROR
        return EXIT_OK


class PatchSyncMetaCommand(BaseCommand):
    name = "sync-meta"
    help = "根据参考分支同名提交，批量同步当前分支一段提交的作者与作者时间"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("source_branch", metavar="SRC_BRANCH", help="参考分支名/引用")
        parser.add_argument("range", metavar="RANGE", help="当前分支提交范围，如 base..HEAD")
        parser.add_argument(
            "-C", "--repo", default=".", metavar="PATH", help="git 仓库路径（默认当前目录）"
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="仅显示将要修改的提交，不改写 git 历史"
        )
        parser.add_argument(
            "--backend",
            choices=["auto", "filter-repo", "filter-branch"],
            default="auto",
            help="历史改写后端（默认 auto：优先 filter-repo，回退 filter-branch）",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        result = ctx.facade.patch.sync_meta_commits(
            args.source_branch,
            args.range,
            repo=args.repo or ".",
            dry_run=args.dry_run,
            backend=args.backend,
            capture_rewrite=(ctx.output_format == "json"),
        )

        if ctx.output_format == "json":
            print(format_json(result))
            return EXIT_RUNTIME_ERROR if result.get("error") else EXIT_OK

        if result.get("error"):
            print(f"错误: {result['error']}", file=sys.stderr)
            return EXIT_RUNTIME_ERROR

        print(f"参考分支: {args.source_branch}")
        print(f"当前分支提交范围: {args.range}")
        if result["total_in_range"] == 0:
            print(f"范围 {args.range} 内没有非 merge 提交，退出。")
            return EXIT_OK

        for change in result["changes"]:
            print(f"- {change['hash'][:12]} {change['title']}")
            print("  ✓ 匹配到参考分支提交:")
            if change.get("source_hash"):
                print(f"    源: {change['source_hash'][:12]} {change['title']}")
            print(f"    作者: {change['old_author']}  ->  {change['new_author']}")
            print(f"    作者时间: {change['old_date']}  ->  {change['new_date']}")

        for skipped in result.get("skipped", []):
            print(f"- {skipped['hash'][:12]} {skipped['title']}")
            if skipped["reason"] == "not_found":
                print(f"  ✗ 未在参考分支 {args.source_branch} 上找到同名提交，跳过。")
            else:
                cands = skipped.get("candidates", [])
                print(
                    f"  ✗ 在参考分支 {args.source_branch} 上找到 {len(cands)} 个同名提交，出于安全考虑跳过。"
                )

        if not result["changes"]:
            print("没有任何提交需要更新，退出。")
            return EXIT_OK

        if args.dry_run:
            print("当前为 --dry-run 模式，不会真正改写 git 历史。")
        elif result["applied"]:
            print(
                f"✓ 作者/时间已通过 git {result['backend']} 刷新完成（共 {result['matched']} 条）。"
            )
        return EXIT_OK


class PatchRewriteMessagesCommand(BaseCommand):
    name = "rewrite-messages"
    help = "按 title 匹配 Linux/openEuler 来源日志并批量改写 commit message"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "-f",
            "--vendor-format",
            dest="vendor_format",
            required=True,
            choices=VENDOR_FORMATS,
            help="厂商格式：zj=字节，tx=腾讯，al=阿里",
        )
        parser.add_argument(
            "-t", "--titles", required=True, metavar="FILE",
            help="title 列表文件（从旧到新，每行一个完整 title）",
        )
        parser.add_argument(
            "-o", "--openeuler-log", required=True, metavar="FILE",
            help="openEuler git log 文件（必填）",
        )
        parser.add_argument(
            "-l", "--linux-log", default=None, metavar="FILE",
            help="Linux git log 文件（可选，传入后优先匹配 Linux）",
        )
        parser.add_argument(
            "-C", "-r", "--repo", default=".", metavar="PATH",
            help="目标 git 仓库路径（默认当前目录）",
        )
        parser.add_argument(
            "-R", "--range", dest="commit_range", default=None, metavar="REV_RANGE",
            help="只改写指定提交范围，如 base..HEAD",
        )
        parser.add_argument(
            "-n", "--dry-run", action="store_true",
            help="只打印 WOULD/FAIL 计划，不改写历史",
        )
        parser.add_argument(
            "--downstream-prefix",
            default=DOWNSTREAM_TITLE_PREFIX,
            help=f"zj 格式下游 title 前缀（默认 {DOWNSTREAM_TITLE_PREFIX!r}）",
        )
        parser.add_argument(
            "--anbz",
            default=ANBZ_LINE,
            help=f"al 格式 ANBZ 标记行（默认 {ANBZ_LINE!r}）",
        )
        parser.add_argument(
            "--signoff-line",
            default=SIGNOFF_LINE,
            help="自动补齐的 Signed-off-by 行（传空字符串可禁用）",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        report = ctx.facade.message_rewriter.rewrite_messages(
            vendor_format=args.vendor_format,
            titles_file=Path(args.titles),
            openeuler_log=Path(args.openeuler_log),
            linux_log=Path(args.linux_log) if args.linux_log else None,
            repo=Path(args.repo),
            commit_range=args.commit_range,
            dry_run=args.dry_run,
            downstream_prefix=args.downstream_prefix,
            anbz_line=args.anbz,
            signoff_line=args.signoff_line,
        )
        payload = report.to_dict()

        if ctx.output_format == "json":
            print(format_json(payload))
            return EXIT_RUNTIME_ERROR if report.error else EXIT_OK

        if report.error and not report.items:
            print(f"error: {report.error}", file=sys.stderr)
            return EXIT_RUNTIME_ERROR

        for item in payload["items"]:
            print(format_rewrite_item(item))
        print(
            format_rewrite_summary(
                report.total,
                success=report.success,
                failed=report.failed,
                would=report.would,
            )
        )
        return EXIT_RUNTIME_ERROR if report.error else EXIT_OK


def build_group() -> CommandGroup:
    return CommandGroup(
        name="patch",
        description="Git 补丁核查、批量 cherry-pick、作者元信息同步与提交信息改写",
        commands=[
            PatchCheckCommand(),
            PatchCherryPickCommand(),
            PatchSyncMetaCommand(),
            PatchRewriteMessagesCommand(),
        ],
    )
