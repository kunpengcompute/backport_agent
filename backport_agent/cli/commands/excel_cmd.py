# -*- coding: utf-8 -*-
"""Unified CLI commands for `excel`: split, export-commits."""

import argparse
from pathlib import Path

from backport_agent.cli.base import BaseCommand, CommandGroup
from backport_agent.cli.formatters import format_json
from backport_agent.core.context import AppContext
from backport_agent.core.errors import EXIT_OK
from backport_agent.services.excel.service import DEFAULT_PROGRESS_INTERVAL


class ExcelSplitCommand(BaseCommand):
    name = "split"
    help = "按 Commit信息 列换行符展开 Excel 工作簿行"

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
    help = "从 Excel Commit信息 列导出 '12位hash    title' 提交列表"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("input", metavar="INPUT", help="输入 Excel 文件（.xlsx/.xlsm）")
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
        description="Excel Commit信息 列拆行与补丁提交列表导出（延迟加载 openpyxl）",
        commands=[ExcelSplitCommand(), ExcelExportCommitsCommand()],
    )
