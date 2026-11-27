# -*- coding: utf-8 -*-
"""Lazy bridge connecting unified CLI to existing src/specdeps package."""

import importlib
import sys
from pathlib import Path
from typing import Callable, List, Optional


def _ensure_specdeps_on_path() -> None:
    """Ensure <repo_root>/src is importable in zero-install mode."""
    src_dir = str(Path(__file__).resolve().parents[3] / "src")
    if Path(src_dir).is_dir() and src_dir not in sys.path:
        sys.path.insert(0, src_dir)


class SpecDepsService:
    """Thin adapter delegating spec topology and reinstall commands to specdeps."""

    _MODULE_MAP = {
        "topology": "specdeps.cli",
        "reinstall-plan": "specdeps.reinstall.cli",
        "reinstall-json": "specdeps.reinstall.json_cli",
        "txt-to-json": "specdeps.reinstall.txt_cli",
        "reinstall-iso": "specdeps.reinstall.iso_cli",
        "reinstall-apply": "specdeps.reinstall.apply_cli",
        "reinstall-source": "specdeps.reinstall.source_cli",
    }

    def _load_entry(self, action: str) -> Callable[[Optional[List[str]]], int]:
        _ensure_specdeps_on_path()
        module_name = self._MODULE_MAP[action]
        mod = importlib.import_module(module_name)
        return mod.main

    def run_action(self, action: str, argv: List[str]) -> int:
        entry = self._load_entry(action)
        return int(entry(argv))
