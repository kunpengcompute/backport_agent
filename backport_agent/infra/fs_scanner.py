# -*- coding: utf-8 -*-
"""Pluggable filesystem scanner backends with native acceleration & stdlib fallback."""

import json
import logging
import os
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

from backport_agent.core.errors import ValidationError
from backport_agent.infra.native import find_native_binary

LOG = logging.getLogger(__name__)
SCANNER_CHOICES = ("auto", "native", "python")


class FileScannerBackend(ABC):
    """Strategy interface for basename-filtered directory tree scanning."""

    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this backend can execute in the current environment."""

    @abstractmethod
    def scan(
        self,
        roots: Sequence[Path],
        target_names: Optional[Set[str]] = None,
    ) -> Tuple[Dict[str, List[str]], List[str]]:
        """Scan roots and return (basename -> deduped paths, warnings)."""


def _dedupe_index(index: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """Deduplicate matched paths per basename by realpath while preserving order."""
    for filename, paths in index.items():
        deduped: List[str] = []
        seen: Set[str] = set()
        for path in paths:
            real_path = os.path.realpath(path)
            if real_path in seen:
                continue
            seen.add(real_path)
            deduped.append(path)
        index[filename] = deduped
    return index


class ScandirTargetScanner(FileScannerBackend):
    """Pure-stdlib high-efficiency scanner using os.scandir with live target filtering.

    Avoids storing non-matching files in memory, cutting memory usage by >99%
    on large system trees such as /usr and /lib.
    """

    name = "python"

    def is_available(self) -> bool:
        return True

    def scan(
        self,
        roots: Sequence[Path],
        target_names: Optional[Set[str]] = None,
    ) -> Tuple[Dict[str, List[str]], List[str]]:
        index: Dict[str, List[str]] = {}
        warnings: List[str] = []

        for root in roots:
            root_str = str(root)
            if not root.exists():
                warnings.append(f"警告: 搜索目录不存在，已跳过: {root_str}")
                continue
            if not root.is_dir():
                warnings.append(f"警告: 搜索路径不是目录，已跳过: {root_str}")
                continue

            stack: List[str] = [root_str]
            while stack:
                current_dir = stack.pop()
                try:
                    with os.scandir(current_dir) as it:
                        entries = list(it)
                except OSError as exc:
                    target = getattr(exc, "filename", current_dir) or current_dir
                    warnings.append(f"警告: 无法访问目录 {target}: {exc}")
                    continue

                subdirs: List[str] = []
                matched_files: List[Tuple[str, str]] = []
                for entry in entries:
                    try:
                        is_dir_follow = entry.is_dir(follow_symlinks=True)
                    except OSError:
                        is_dir_follow = False

                    if is_dir_follow:
                        try:
                            is_link = entry.is_symlink()
                        except OSError:
                            is_link = False
                        if not is_link:
                            subdirs.append(entry.path)
                        continue

                    if target_names is None or entry.name in target_names:
                        matched_files.append((entry.name, os.path.abspath(entry.path)))

                if matched_files:
                    matched_files.sort(key=lambda pair: pair[0])
                    for fname, full_path in matched_files:
                        index.setdefault(fname, []).append(full_path)

                if subdirs:
                    subdirs.sort(reverse=True)
                    stack.extend(subdirs)

        return _dedupe_index(index), warnings


class NativeBinaryScanner(FileScannerBackend):
    """Sidecar native accelerator adapter (Go/Rust backport-core binary)."""

    name = "native"

    def __init__(self, binary_path: Optional[Path] = None) -> None:
        self._explicit_binary = binary_path
        self._resolved_binary: Optional[Path] = None

    def _binary(self) -> Optional[Path]:
        if self._explicit_binary is not None:
            return self._explicit_binary
        if self._resolved_binary is None:
            self._resolved_binary = find_native_binary()
        return self._resolved_binary

    def is_available(self) -> bool:
        binary = self._binary()
        return binary is not None and binary.is_file() and os.access(str(binary), os.X_OK)

    def scan(
        self,
        roots: Sequence[Path],
        target_names: Optional[Set[str]] = None,
    ) -> Tuple[Dict[str, List[str]], List[str]]:
        binary = self._binary()
        if binary is None:
            raise RuntimeError("native scanner binary backport-core not found")

        payload = {
            "roots": [str(r) for r in roots],
            "targets": sorted(target_names) if target_names is not None else [],
            "match_all": target_names is None,
        }
        proc = subprocess.run(
            [str(binary), "scan-files"],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"native scanner failed (rc={proc.returncode}): {err_msg}")

        data = json.loads((proc.stdout or b"{}").decode("utf-8", errors="replace"))
        raw_matches = data.get("matches", {})
        warnings = [str(w) for w in data.get("warnings", [])]
        index: Dict[str, List[str]] = {}
        if isinstance(raw_matches, dict):
            for name, paths in raw_matches.items():
                if isinstance(paths, list):
                    index[str(name)] = [str(p) for p in paths]
        return _dedupe_index(index), warnings


class FallbackFileScanner(FileScannerBackend):
    """Tries native binary first, transparently falling back to Python scandir."""

    def __init__(
        self,
        native_scanner: Optional[NativeBinaryScanner] = None,
        python_scanner: Optional[ScandirTargetScanner] = None,
    ) -> None:
        self._native = native_scanner or NativeBinaryScanner()
        self._python = python_scanner or ScandirTargetScanner()
        self.name = "native" if self._native.is_available() else "python"

    def is_available(self) -> bool:
        return True

    def scan(
        self,
        roots: Sequence[Path],
        target_names: Optional[Set[str]] = None,
    ) -> Tuple[Dict[str, List[str]], List[str]]:
        if self._native.is_available():
            try:
                self.name = "native"
                return self._native.scan(roots, target_names)
            except Exception as exc:
                LOG.warning("原生扫描器执行失败，回退至 Python scandir 引擎: %s", exc)
        self.name = "python"
        return self._python.scan(roots, target_names)


def create_file_scanner(
    mode: str = "auto",
    *,
    binary_path: Optional[Path] = None,
) -> FileScannerBackend:
    """Factory creating the requested FileScannerBackend strategy."""
    if mode not in SCANNER_CHOICES:
        raise ValidationError(f"不支持的 scanner 模式: {mode}（可选: {', '.join(SCANNER_CHOICES)}）")
    if mode == "python":
        return ScandirTargetScanner()
    if mode == "native":
        native = NativeBinaryScanner(binary_path=binary_path)
        if not native.is_available():
            raise ValidationError(
                "未找到原生加速二进制 backport-core（请先执行 native/backport-core/build.sh "
                "或设置 BACKPORT_CORE_BIN，或使用 --scanner auto/python）"
            )
        return native
    return FallbackFileScanner(
        native_scanner=NativeBinaryScanner(binary_path=binary_path)
    )
