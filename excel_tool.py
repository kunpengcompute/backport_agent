#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
[兼容壳] Excel 补丁清单清洗与 Commit 导出入口，已统一收编至 `python3 backport.py excel <clean|export-commits|split>`。

保留本文件以兼容既有命令行调用和 Python 函数导入：
  - `python3 excel_tool.py INPUT OUTPUT [-c/--commits] [-d/--dedup]` -> `excel clean`
  - `python3 excel_tool.py export-commits INPUT OUTPUT`               -> `excel export-commits`
"""

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backport_agent.services.excel.service import (  # noqa: E402
    AR_NUMBER_HEADER,
    AR_SUB_NUMBER_HEADER,
    COMMIT_BLOCK_START,
    COMMIT_EXPORT_SEPARATOR,
    COMMIT_ID_HEADER,
    COMMIT_ID_HEX_PATTERN,
    COMMIT_INFO_HEADER,
    COMMIT_MSG_HEADER,
    DEFAULT_PROGRESS_INTERVAL,
    INPUT_SUFFIXES,
    MODULE_INFO_HEADER,
    OUTPUT_SUFFIXES,
    SUPPORTED_SUFFIXES,
    clean_sheet_rows,
    split_commit_blocks,
)

__all__ = [
    "INPUT_SUFFIXES",
    "OUTPUT_SUFFIXES",
    "SUPPORTED_SUFFIXES",
    "DEFAULT_PROGRESS_INTERVAL",
    "COMMIT_INFO_HEADER",
    "COMMIT_EXPORT_SEPARATOR",
    "COMMIT_ID_HEADER",
    "COMMIT_MSG_HEADER",
    "MODULE_INFO_HEADER",
    "AR_NUMBER_HEADER",
    "AR_SUB_NUMBER_HEADER",
    "COMMIT_BLOCK_START",
    "COMMIT_ID_HEX_PATTERN",
    "split_commit_blocks",
    "clean_sheet_rows",
    "clean_workbook",
    "split_worksheet",
    "split_workbook",
    "collect_commits",
    "export_commits",
    "main",
]


def _service():
    from backport_agent.services.excel.service import ExcelService

    return ExcelService()


def clean_workbook(
    input_file: Path,
    output_file: Path,
    commits_only: bool = False,
    commit_dedup: bool = False,
) -> Dict[str, Any]:
    return _service().clean_workbook(
        input_file,
        output_file,
        commits_only=commits_only,
        commit_dedup=commit_dedup,
    )


def split_worksheet(
    worksheet: Any, progress_interval: int = DEFAULT_PROGRESS_INTERVAL
) -> Dict[str, int]:
    return _service().split_worksheet(worksheet, progress_interval=progress_interval)


def split_workbook(
    input_file: Path,
    output_file: Path,
    progress_interval: int = DEFAULT_PROGRESS_INTERVAL,
) -> Dict[str, int]:
    return _service().split_workbook(
        input_file, output_file, progress_interval=progress_interval
    )


def collect_commits(input_file: Path) -> Dict[str, Any]:
    return _service().collect_commits(input_file)


def export_commits(input_file: Path, output_file: Path) -> Dict[str, int]:
    return _service().export_commits(input_file, output_file)


def main(argv: Optional[Sequence[str]] = None) -> int:
    from backport_agent.cli.app import main as unified_main

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    prog = Path(sys.argv[0]).name or "excel_tool.py"
    if raw_argv and raw_argv[0] == "export-commits":
        return unified_main(["excel", "export-commits"] + raw_argv[1:], prog=prog)
    return unified_main(["excel", "clean"] + raw_argv, prog=prog)


if __name__ == "__main__":
    sys.exit(main())
