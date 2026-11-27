# -*- coding: utf-8 -*-
"""Unified CLI entrypoint with lazy group loading, stderr logs, and semantic exit codes."""

import argparse
import logging
import sys
from typing import List, Optional, Sequence, Tuple

from backport_agent import __version__
from backport_agent.cli.base import LazyCommandRegistry, OUTPUT_FORMATS
from backport_agent.cli.formatters import format_json
from backport_agent.core.context import AppContext
from backport_agent.core.errors import (
    BackportError,
    EXIT_OK,
    EXIT_RUNTIME_ERROR,
    EXIT_VALIDATION_ERROR,
)


def create_default_registry() -> LazyCommandRegistry:
    """Register all built-in command groups lazily by module path."""
    registry = LazyCommandRegistry()
    registry.register(
        "patch",
        "Git 补丁核查、批量 cherry-pick、作者元信息同步与提交信息改写",
        "backport_agent.cli.commands.patch_cmd",
        "build_group",
    )
    registry.register(
        "branch",
        "Git 多分支最近公共祖先（LCA）定位与差异补丁数目统计",
        "backport_agent.cli.commands.branch_cmd",
        "build_group",
    )
    registry.register(
        "pr",
        "Gitee / GitCode / AtomGit PR 统计与提交列表提取",
        "backport_agent.cli.commands.pr_cmd",
        "build_group",
    )
    registry.register(
        "file",
        "目标环境文件存在性批量检索（支持原生加速与系统目录族策略）",
        "backport_agent.cli.commands.file_cmd",
        "build_group",
    )
    registry.register(
        "excel",
        "Excel Commit信息 列拆行与补丁提交列表导出",
        "backport_agent.cli.commands.excel_cmd",
        "build_group",
    )
    registry.register(
        "spec",
        "RPM Spec 仓库依赖拓扑提取与报告生成",
        "backport_agent.cli.commands.spec_cmd",
        "build_spec_group",
    )
    registry.register(
        "reinstall",
        "RPM/DEB 卸载重装规划与执行编排",
        "backport_agent.cli.commands.spec_cmd",
        "build_reinstall_group",
    )
    return registry


def _configure_logging(verbose: bool) -> None:
    """Route all logging exclusively to stderr to keep stdout clean for JSON/pipes."""
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(message)s"))
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.DEBUG if verbose else logging.INFO)


def _format_top_help(prog: str, registry: LazyCommandRegistry) -> str:
    lines = [
        f"usage: {prog} [-h] [--version] [-v] [--format {{text,json}}] <group> <subcommand> [options]",
        "",
        "backport_agent 统一补丁回溯与工程效率 CLI（免安装开箱即用）。",
        "",
        "全局选项:",
        "  -h, --help            显示帮助信息并退出",
        "  --version             显示版本号并退出",
        "  -v, --verbose         输出详细调试日志（输出至 stderr）",
        "  --format {text,json}  输出格式：text（默认）或 json（stdout 纯净 JSON）",
        "",
        "可用命令组:",
    ]
    for spec in registry.list_specs():
        lines.append(f"  {spec.name:<12} {spec.description}")
    lines.extend(
        [
            "",
            "退出码约定:",
            "  0  执行成功",
            "  1  运行时 / Git / IO / 依赖错误",
            "  2  参数或输入校验错误",
            "  3  非交互 cherry-pick 冲突暂停",
            "",
            f"运行 '{prog} <group> --help' 查看各命令组下的子命令。",
        ]
    )
    return "\n".join(lines)


def _extract_leading_globals(
    argv: Sequence[str],
) -> Tuple[Optional[str], bool, bool, bool, List[str]]:
    """Parse leading global flags before <group> without loading any subcommand modules."""
    output_format: Optional[str] = None
    verbose = False
    show_help = False
    show_version = False
    rest: List[str] = []

    i = 0
    n = len(argv)
    while i < n:
        token = argv[i]
        if token in ("-h", "--help"):
            show_help = True
            i += 1
            continue
        if token == "--version":
            show_version = True
            i += 1
            continue
        if token in ("-v", "--verbose"):
            verbose = True
            i += 1
            continue
        if token == "--format":
            if i + 1 >= n or argv[i + 1] not in OUTPUT_FORMATS:
                raise argparse.ArgumentTypeError(
                    f"--format 参数无效，仅支持: {', '.join(OUTPUT_FORMATS)}"
                )
            output_format = argv[i + 1]
            i += 2
            continue
        if token.startswith("--format="):
            val = token.split("=", 1)[1]
            if val not in OUTPUT_FORMATS:
                raise argparse.ArgumentTypeError(
                    f"--format 参数无效: {val}（仅支持: {', '.join(OUTPUT_FORMATS)}）"
                )
            output_format = val
            i += 1
            continue
        rest = list(argv[i:])
        break

    return output_format, verbose, show_help, show_version, rest


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    prog: str = "backport",
    registry: Optional[LazyCommandRegistry] = None,
) -> int:
    """Unified CLI main entrypoint."""
    reg = registry or create_default_registry()
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    try:
        top_format, top_verbose, show_help, show_version, rest = (
            _extract_leading_globals(raw_argv)
        )
    except argparse.ArgumentTypeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR

    if show_version:
        print(f"{prog} {__version__}")
        return EXIT_OK

    if show_help or not rest:
        print(_format_top_help(prog, reg))
        return EXIT_OK if show_help else EXIT_VALIDATION_ERROR

    group_name = rest[0]
    group_argv = rest[1:]

    if not reg.has_group(group_name):
        msg = f"未知命令组: '{group_name}'（可用: {', '.join(s.name for s in reg.list_specs())}）"
        if top_format == "json":
            print(
                format_json(
                    {
                        "error": msg,
                        "error_type": "ValidationError",
                        "exit_code": EXIT_VALIDATION_ERROR,
                    }
                )
            )
        else:
            print(f"错误: {msg}", file=sys.stderr)
        return EXIT_VALIDATION_ERROR

    group = reg.load_group(group_name)

    # Passthrough shortcut: allow `backport spec topology --help` to reach specdeps directly
    if group_argv and not group_argv[0].startswith("-"):
        candidate_cmd = group.get_command(group_argv[0])
        if candidate_cmd is not None and candidate_cmd.passthrough_args:
            _configure_logging(top_verbose)
            ctx = AppContext(
                output_format=top_format or "text",
                verbose=top_verbose,
            )
            ns = argparse.Namespace(passthrough=group_argv[1:])
            try:
                return candidate_cmd.execute(ns, ctx)
            except SystemExit as exc:
                return int(exc.code) if isinstance(exc.code, int) else EXIT_RUNTIME_ERROR

    parser = group.build_parser(prog=f"{prog} {group_name}")
    try:
        parsed = parser.parse_args(group_argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_VALIDATION_ERROR

    effective_format = (
        getattr(parsed, "output_format", None) or top_format or "text"
    )
    effective_verbose = bool(top_verbose or getattr(parsed, "verbose", False))
    _configure_logging(effective_verbose)

    ctx = AppContext(
        output_format=effective_format,
        verbose=effective_verbose,
    )
    cmd = getattr(parsed, "_command_obj", None)
    if cmd is None:
        parser.print_help()
        return EXIT_VALIDATION_ERROR

    try:
        return int(cmd.execute(parsed, ctx))
    except BackportError as exc:
        if effective_format == "json":
            print(format_json(exc.to_dict()))
        else:
            print(f"错误: {exc.message}", file=sys.stderr)
        return exc.exit_code
    except OSError as exc:
        err_msg = f"IO 错误: {exc}"
        if effective_format == "json":
            print(
                format_json(
                    {
                        "error": err_msg,
                        "error_type": exc.__class__.__name__,
                        "exit_code": EXIT_RUNTIME_ERROR,
                    }
                )
            )
        else:
            print(f"错误: {err_msg}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR
    except Exception as exc:
        err_msg = str(exc) or exc.__class__.__name__
        if effective_format == "json":
            print(
                format_json(
                    {
                        "error": err_msg,
                        "error_type": exc.__class__.__name__,
                        "exit_code": EXIT_RUNTIME_ERROR,
                    }
                )
            )
        else:
            print(f"错误: {err_msg}", file=sys.stderr)
        return EXIT_RUNTIME_ERROR
