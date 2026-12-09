#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
[兼容壳] 批量提交信息改写工具入口，已统一收编至 `python3 backport.py patch rewrite-messages`。

保留本文件以兼容既有 `-f/--format` 命令行调用、`--msg-filter` 回调及 Python 函数导入。
"""

import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

_REPO_ROOT = str(Path(__file__).resolve().parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from backport_agent.infra.git_log_index import PythonGitIndexBackend  # noqa: E402
from backport_agent.services.patch.message_rewriter import (  # noqa: E402
    ANBZ_LINE,
    DOWNSTREAM_TITLE_PREFIX,
    SIGNOFF_LINE,
    VENDOR_FORMATS,
    find_source,
    format_title_and_header,
    read_titles,
    resolve_log_title,
    rewrite_commit_message,
    run_msg_filter_stdin as cmd_msg_filter,
)

__all__ = [
    "VENDOR_FORMATS",
    "DOWNSTREAM_TITLE_PREFIX",
    "ANBZ_LINE",
    "SIGNOFF_LINE",
    "read_titles",
    "parse_git_log",
    "resolve_log_title",
    "find_source",
    "format_title_and_header",
    "rewrite_commit_message",
    "cmd_msg_filter",
    "main",
]


def parse_git_log(path: Path) -> Dict[str, List[str]]:
    return PythonGitIndexBackend().parse_git_log(path)


def _translate_legacy_argv(raw_argv: Sequence[str]) -> List[str]:
    """Map legacy `--format {zj,tx,al}` to `--vendor-format` without colliding with global `--format`."""
    translated: List[str] = []
    i = 0
    n = len(raw_argv)
    while i < n:
        tok = raw_argv[i]
        if tok == "--format" and i + 1 < n and raw_argv[i + 1] in VENDOR_FORMATS:
            translated.extend(["--vendor-format", raw_argv[i + 1]])
            i += 2
            continue
        if tok.startswith("--format="):
            val = tok.split("=", 1)[1]
            if val in VENDOR_FORMATS:
                translated.append(f"--vendor-format={val}")
                i += 1
                continue
        translated.append(tok)
        i += 1
    return translated


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if len(raw_argv) == 2 and raw_argv[0] == "--msg-filter":
        return cmd_msg_filter(raw_argv[1])

    from backport_agent.cli.app import main as unified_main

    return unified_main(
        ["patch", "rewrite-messages"] + _translate_legacy_argv(raw_argv),
        prog=Path(sys.argv[0]).name or "rewrite_commit_messages.py",
    )


if __name__ == "__main__":
    sys.exit(main())
