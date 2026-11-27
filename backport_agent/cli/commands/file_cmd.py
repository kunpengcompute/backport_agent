# -*- coding: utf-8 -*-
"""Unified CLI commands for `file`: check."""

import argparse
import sys
from pathlib import Path

from backport_agent.cli.base import BaseCommand, CommandGroup
from backport_agent.cli.formatters import format_json, format_table
from backport_agent.core.context import AppContext
from backport_agent.core.errors import EXIT_OK, ValidationError
from backport_agent.infra.fs_scanner import SCANNER_CHOICES
from backport_agent.services.file_check.roots import OS_FAMILY_CHOICES
from backport_agent.services.file_check.service import (
    RESULT_HEADERS,
    read_input_names,
)


class FileCheckCommand(BaseCommand):
    name = "check"
    help = "按 basename 批量检查 ko/so/头文件/二进制文件是否存在于目标目录树"

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "-i", "--input", required=True, metavar="FILE",
            help="输入文件路径，每行一个待检查的文件名",
        )
        parser.add_argument(
            "--csv", dest="csv_file", default=None, metavar="FILE",
            help="可选：将检查结果写出为 CSV 文件",
        )
        parser.add_argument(
            "--roots", nargs="+", default=None, metavar="PATH",
            help="搜索根目录列表（指定后覆盖自动系统目录）",
        )
        parser.add_argument(
            "--os-family",
            choices=OS_FAMILY_CHOICES,
            default="auto",
            help="默认搜索目录的系统族（默认 auto）",
        )
        parser.add_argument(
            "--scanner",
            choices=SCANNER_CHOICES,
            default="auto",
            help="扫描引擎: auto（原生优先，缺失回退 Python）/ native / python",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        input_file = Path(args.input)
        if not input_file.exists():
            raise ValidationError(f"输入文件不存在: {input_file}")
        if not input_file.is_file():
            raise ValidationError(f"输入路径不是普通文件: {input_file}")

        try:
            names = read_input_names(input_file)
        except OSError as exc:
            raise ValidationError(f"无法读取输入文件 {input_file}: {exc}") from exc

        if not names:
            raise ValidationError("输入文件中没有可检查的文件名")

        report = ctx.facade.file_check.check_files(
            names,
            roots=args.roots,
            os_family=args.os_family,
            scanner_mode=args.scanner,
            csv_file=Path(args.csv_file) if args.csv_file else None,
        )

        for warning in report.warnings:
            print(warning, file=sys.stderr)

        if ctx.output_format == "json":
            print(format_json(report.to_dict()))
            return EXIT_OK

        print(format_table(report.results, RESULT_HEADERS))
        print(
            f"总计: {report.total}，命中: {report.found}，未命中: {report.not_found}"
        )
        if report.csv_file:
            print(f"CSV 已写出: {report.csv_file}")
        return EXIT_OK


def build_group() -> CommandGroup:
    return CommandGroup(
        name="file",
        description="目标环境文件存在性批量检索（支持原生加速与目录族策略）",
        commands=[FileCheckCommand()],
    )
