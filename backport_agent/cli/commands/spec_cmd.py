# -*- coding: utf-8 -*-
"""Unified CLI bridge commands for `spec` and `reinstall` (backed by src/specdeps)."""

import argparse

from backport_agent.cli.base import BaseCommand, CommandGroup
from backport_agent.core.context import AppContext


class _SpecDepsPassthroughCommand(BaseCommand):
    passthrough_args = True

    def __init__(self, name: str, action: str, help_text: str) -> None:
        self.name = name
        self._action = action
        self.help = help_text
        self.description = help_text

    def configure(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "passthrough",
            nargs=argparse.REMAINDER,
            help="透传给底层 specdeps 命令的参数（可加 --help 查看详情）",
        )

    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        forwarded = list(getattr(args, "passthrough", []) or [])
        return ctx.facade.spec.run_action(self._action, forwarded)


def build_spec_group() -> CommandGroup:
    return CommandGroup(
        name="spec",
        description="RPM Spec 仓库依赖拓扑提取与可视化报告",
        commands=[
            _SpecDepsPassthroughCommand(
                "topology",
                "topology",
                "提取 RPM spec 安装依赖拓扑（等价 specdeps）",
            ),
        ],
    )


def build_reinstall_group() -> CommandGroup:
    return CommandGroup(
        name="reinstall",
        description="基于依赖拓扑/ISO/源仓库的 RPM/DEB 卸载重装编排工具集",
        commands=[
            _SpecDepsPassthroughCommand(
                "plan",
                "reinstall-plan",
                "基于拓扑规划并执行包重装（等价 specdeps-reinstall）",
            ),
            _SpecDepsPassthroughCommand(
                "json",
                "reinstall-json",
                "根据包名与升级包路径生成 reinstall JSON（等价 specdeps-reinstall-json）",
            ),
            _SpecDepsPassthroughCommand(
                "txt-to-json",
                "txt-to-json",
                "将易读 reinstall TXT 转换为 JSON 输入（等价 specdeps-txt-to-json）",
            ),
            _SpecDepsPassthroughCommand(
                "iso",
                "reinstall-iso",
                "基于挂载 ISO 源生成并执行重装计划（等价 specdeps-iso-reinstall）",
            ),
            _SpecDepsPassthroughCommand(
                "apply",
                "reinstall-apply",
                "预览或执行 reinstall JSON 动作（等价 specdeps-apply-reinstall）",
            ),
            _SpecDepsPassthroughCommand(
                "source",
                "reinstall-source",
                "基于配置仓库源生成并执行重装计划（等价 specdeps-source-reinstall）",
            ),
        ],
    )
