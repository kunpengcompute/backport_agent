#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
[兼容壳] 文件存在性批量检查工具入口，已统一收编至 `python3 backport.py file check`。

保留本文件以兼容既有命令行调用和 Python 函数导入。
"""

import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backport_agent.cli.formatters import format_table as _format_table  # noqa: E402
from backport_agent.services.file_check.roots import (  # noqa: E402
    DEFAULT_ROOTS,
    OS_FAMILY_CHOICES,
    detect_os_family,
    get_default_roots,
    get_search_roots,
    resolve_roots as _resolve_roots,
)
from backport_agent.services.file_check.service import (  # noqa: E402
    build_rows as _build_rows,
    count_summary as _count_summary,
    write_csv,
)

__all__ = [
    "DEFAULT_ROOTS",
    "OS_FAMILY_CHOICES",
    "detect_os_family",
    "get_default_roots",
    "get_search_roots",
    "_resolve_roots",
    "_walk_and_index",
    "_build_rows",
    "_format_table",
    "_write_csv",
    "_count_summary",
    "main",
]


def _walk_and_index(
    roots: Sequence[Path],
    target_names: Optional[Set[str]] = None,
) -> Tuple[Dict[str, List[str]], List[str]]:
    from backport_agent.infra.fs_scanner import ScandirTargetScanner

    return ScandirTargetScanner().scan(roots, target_names=target_names)


def _write_csv(
    rows: Sequence[Dict[str, str]],
    headers: Sequence[str],
    output_file: Path,
) -> None:
    write_csv(rows, output_file, headers=headers)


def main(argv: Optional[Sequence[str]] = None) -> int:
    from backport_agent.cli.app import main as unified_main

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    return unified_main(
        ["file", "check"] + raw_argv,
        prog=Path(sys.argv[0]).name or "file_check_tool.py",
    )


if __name__ == "__main__":
    sys.exit(main())
