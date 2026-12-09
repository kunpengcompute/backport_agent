# -*- coding: utf-8 -*-
"""BaseCommand, CommandGroup, and LazyCommandRegistry for millisecond startup."""

import argparse
import importlib
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from backport_agent.core.context import AppContext

OUTPUT_FORMATS = ("text", "json")


def add_common_output_flags(parser: argparse.ArgumentParser) -> None:
    """Attach optional --format and -v/--verbose flags to any subcommand parser."""
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=OUTPUT_FORMATS,
        default=None,
        help="输出格式: text（默认）或 json（stdout 纯净 JSON，日志走 stderr）",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=False,
        help="输出详细调试日志（至 stderr）",
    )


class BaseCommand(ABC):
    """Single executable CLI subcommand within a CommandGroup."""

    name: str = ""
    help: str = ""
    description: str = ""
    aliases: Sequence[str] = ()
    passthrough_args: bool = False

    @abstractmethod
    def configure(self, parser: argparse.ArgumentParser) -> None:
        """Register arguments on the subcommand ArgumentParser."""

    @abstractmethod
    def execute(self, args: argparse.Namespace, ctx: AppContext) -> int:
        """Execute command logic and return a semantic exit code."""


class CommandGroup:
    """Logical group of related subcommands (e.g. patch, pr, file, excel)."""

    def __init__(
        self,
        name: str,
        description: str,
        commands: Sequence[BaseCommand],
    ) -> None:
        self.name = name
        self.description = description
        self._commands: Dict[str, BaseCommand] = {cmd.name: cmd for cmd in commands}

    @property
    def commands(self) -> List[BaseCommand]:
        return list(self._commands.values())

    def get_command(self, name: str) -> Optional[BaseCommand]:
        return self._commands.get(name)

    def build_parser(self, prog: str) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog=prog,
            description=self.description,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        add_common_output_flags(parser)
        sub = parser.add_subparsers(dest="subcommand", required=True)
        for cmd in self.commands:
            sub_parser = sub.add_parser(
                cmd.name,
                aliases=list(cmd.aliases),
                help=cmd.help,
                description=cmd.description or cmd.help,
                formatter_class=argparse.RawDescriptionHelpFormatter,
                add_help=not cmd.passthrough_args,
            )
            if not cmd.passthrough_args:
                add_common_output_flags(sub_parser)
            cmd.configure(sub_parser)
            sub_parser.set_defaults(_command_obj=cmd)
        return parser


@dataclass(frozen=True)
class LazyGroupSpec:
    """Deferred group descriptor resolved via importlib only when invoked."""

    name: str
    description: str
    module_path: str
    factory_name: str = "build_group"


class LazyCommandRegistry:
    """Registry that imports command group modules strictly on demand."""

    def __init__(self) -> None:
        self._specs: Dict[str, LazyGroupSpec] = {}
        self._loaded: Dict[str, CommandGroup] = {}

    def register(
        self,
        name: str,
        description: str,
        module_path: str,
        factory_name: str = "build_group",
    ) -> None:
        self._specs[name] = LazyGroupSpec(
            name=name,
            description=description,
            module_path=module_path,
            factory_name=factory_name,
        )

    def list_specs(self) -> List[LazyGroupSpec]:
        return list(self._specs.values())

    def has_group(self, name: str) -> bool:
        return name in self._specs

    def load_group(self, name: str) -> CommandGroup:
        if name in self._loaded:
            return self._loaded[name]
        spec = self._specs[name]
        module = importlib.import_module(spec.module_path)
        factory = getattr(module, spec.factory_name)
        group: CommandGroup = factory()
        self._loaded[name] = group
        return group
