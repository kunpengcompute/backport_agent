# -*- coding: utf-8 -*-
"""Unified CLI commands for `excel`: clean, export-commits, split."""

import argparse
from pathlib import Path

from backport_agent.cli.base import BaseCommand, CommandGroup
from backport_agent.cli.formatters import format_json
from backport_agent.core.context import AppContext
from backport_agent.core.errors import EXIT_OK
from backport_agent.services.excel.service import DEFAULT_PROGRESS_INTERVAL


class ExcelCleanCommand(BaseCommand):
    name = "clean"
    help = "清洗补丁清单（按 hex; 边界拆分为 commit id/commit信息、合并跨行标题并去重）"
    description = (
        "清洗 .xls/.xlsx/.xlsm 补丁清单：按 4~40位hex+分号 边界拆分 Commit信息 为 commit id / commit信息 两列，\n"
        "自动合并跨表格行断行标题并按 AR编号+AR子编号+commit信息 去重。\n"
        "输出内容由 -c/--commits 决定（不加输出全量，加 -c 仅输出去重 commit 两列），\n"
        "输出格式由 OUTPUT 扩展名决定（.xlsx/.xlsm/.xls 为表格，.txt 为文本）。"
    )

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "input", metavar="INPUT", help="输入补丁清单（.xls/.xlsx/.xlsm）"
        )
        parser.add_argument(
            "output",
            metavar="OUTPUT",
            help="输出文件（.xlsx/.xlsm/.xls=Excel 表格，.txt=文本）",
        )
        parser.add_argument(
            "-c",
            "--commits",
            dest="commits",
            action="store_true",
            help="只输出去重后的 commit id / commit信息 两列（.txt 为 12位hash    title）",
        )
        parser.add_argument(
            "-d",
            "--dedup",
            dest="dedup",
            action="store_true",
            help="全量输出额外按 commit id + commit信息 去重（保留首条）",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        input_file = Path(args.input)
        output_file = Path(args.output)
        stats = ctx.facade.excel.clean_workbook(
            input_file,
            output_file,
            commits_only=args.commits,
            commit_dedup=args.dedup,
        )

        if ctx.output_format == "json":
            print(format_json({"output_file": str(output_file), "stats": stats}))
        else:
            print(f"输出文件: {output_file}")
        return EXIT_OK


class ExcelSplitCommand(BaseCommand):
    name = "split"
    help = "[兼容] 原位按 Commit信息 列换行符展开 Excel 工作簿行（保留原单元格格式）"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("input", metavar="INPUT", help="输入 Excel 文件（.xlsx/.xlsm）")
        parser.add_argument("output", metavar="OUTPUT", help="输出 Excel 文件（.xlsx/.xlsm）")
        parser.add_argument(
            "--log-interval",
            type=int,
            default=DEFAULT_PROGRESS_INTERVAL,
            metavar="ROWS",
            help=f"进度日志行间隔，0 表示关闭（默认 {DEFAULT_PROGRESS_INTERVAL}）",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        input_file = Path(args.input)
        output_file = Path(args.output)
        stats = ctx.facade.excel.split_workbook(
            input_file, output_file, progress_interval=args.log_interval
        )

        if ctx.output_format == "json":
            print(format_json({"output_file": str(output_file), "stats": stats}))
        else:
            print(
                "处理完成: sheets={sheets}, scanned_rows={rows_scanned}, "
                "split_rows={rows_split}, added_rows={rows_added}, split_cells={cells_split}".format(
                    **stats
                )
            )
            print(f"输出文件: {output_file}")
        return EXIT_OK


class ExcelExportCommitsCommand(BaseCommand):
    name = "export-commits"
    help = "从 .xls/.xlsx/.xlsm Commit信息 列导出 '12位hash    title' 提交列表文本"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "input", metavar="INPUT", help="输入补丁清单（.xls/.xlsx/.xlsm）"
        )
        parser.add_argument("output", metavar="OUTPUT", help="输出文本文件路径")

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        input_file = Path(args.input)
        output_file = Path(args.output)
        stats = ctx.facade.excel.export_commits(input_file, output_file)

        if ctx.output_format == "json":
            print(format_json({"output_file": str(output_file), "stats": stats}))
        else:
            print(
                "导出完成: sheets={sheets}, skipped_sheets={sheets_skipped}, "
                "scanned_rows={rows_scanned}, commits={commits_exported}, "
                "duplicates_skipped={duplicates_skipped}, "
                "invalid_skipped={invalid_commits_skipped}".format(**stats)
            )
            print(f"输出文件: {output_file}")
        return EXIT_OK


def build_group() -> CommandGroup:
    return CommandGroup(
        name="excel",
        description="Excel 补丁清单清洗、Commit 列表导出与原位拆行（延迟加载 openpyxl/xlrd/xlwt）",
        commands=[
            ExcelCleanCommand(),
            ExcelExportCommitsCommand(),
            ExcelSplitCommand(),
        ],
    )
