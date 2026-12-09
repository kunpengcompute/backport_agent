#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
[兼容壳] PR 统计工具入口，已统一收编至 `python3 backport.py pr stats`。

保留本文件以兼容既有命令行调用和 Python 函数导入。
"""

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backport_agent.infra.http_client import DEFAULT_PER_PAGE as PER_PAGE  # noqa: E402

__all__ = ["PER_PAGE", "_detect_platform", "_fetch_pr_stats", "_read_input_file", "main"]


def _detect_platform(url: str) -> Optional[str]:
    from backport_agent.services.pr.service import PRService

    return PRService().detect_platform(url)


def _fetch_pr_stats(url: str, timeout: int = 15) -> Dict[str, Any]:
    from backport_agent.services.pr.service import PRService

    return PRService().fetch_pr_stats(url, timeout=timeout)


def _read_input_file(path: Path) -> List[str]:
    from backport_agent.services.pr.service import read_pr_urls

    return read_pr_urls(path)


def main(argv: Optional[Sequence[str]] = None) -> int:
    from backport_agent.cli.app import main as unified_main

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    return unified_main(
        ["pr", "stats"] + raw_argv,
        prog=Path(sys.argv[0]).name or "pr_tool.py",
    )


if __name__ == "__main__":
    sys.exit(main())
