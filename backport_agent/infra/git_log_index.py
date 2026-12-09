# -*- coding: utf-8 -*-
"""Pluggable Git log parser backend with Go native acceleration & stdlib fallback."""

import json
import logging
import os
import re
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, List, Optional

from backport_agent.infra.native import find_native_binary

LOG = logging.getLogger(__name__)

HASH_RE = r"[0-9a-fA-F]{40}"
STANDARD_COMMIT_RE = re.compile(r"^commit\s+(" + HASH_RE + r")(?:\s|$)")
ONELINE_COMMIT_RE = re.compile(r"^(" + HASH_RE + r")(?:\x01|\s+)(.*\S)\s*$")


def add_log_entry(
    index: Dict[str, List[str]],
    commit_hash: str,
    title: str,
) -> None:
    commit_hash = commit_hash.lower()
    title = title.strip()
    if not title:
        return
    entries = index.setdefault(title, [])
    if commit_hash not in entries:
        entries.append(commit_hash)


class GitIndexBackend(ABC):
    """Strategy interface for indexing large git log exports by commit title."""

    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this backend can execute in the current environment."""

    @abstractmethod
    def parse_git_log(self, path: Path) -> Dict[str, List[str]]:
        """Parse a standard or oneline git log file into title -> [40-char hashes]."""


class PythonGitIndexBackend(GitIndexBackend):
    """Pure-Python streaming git log parser."""

    name = "python"

    def is_available(self) -> bool:
        return True

    def parse_git_log(self, path: Path) -> Dict[str, List[str]]:
        index: Dict[str, List[str]] = {}
        pending_hash: Optional[str] = None

        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for raw in handle:
                line = raw.rstrip("\r\n")

                one_line = ONELINE_COMMIT_RE.match(line)
                if one_line:
                    add_log_entry(index, one_line.group(1), one_line.group(2))
                    pending_hash = None
                    continue

                commit_line = STANDARD_COMMIT_RE.match(line)
                if commit_line:
                    pending_hash = commit_line.group(1)
                    continue

                if pending_hash and line.startswith("    ") and line.strip():
                    add_log_entry(index, pending_hash, line.strip())
                    pending_hash = None

        return index


class NativeGitIndexBackend(GitIndexBackend):
    """Accelerated git log parser using the backport-core native binary."""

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

    def parse_git_log(self, path: Path) -> Dict[str, List[str]]:
        binary = self._binary()
        if binary is None:
            raise RuntimeError("native git log parser backport-core not found")

        payload = {"path": str(path)}
        proc = subprocess.run(
            [str(binary), "parse-git-log"],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"native git log parser failed (rc={proc.returncode}): {err_msg}")

        data = json.loads((proc.stdout or b"{}").decode("utf-8", errors="replace"))
        raw_index = data.get("index", {})
        result: Dict[str, List[str]] = {}
        if isinstance(raw_index, dict):
            for title, hashes in raw_index.items():
                if isinstance(hashes, list):
                    result[str(title)] = [str(h) for h in hashes]
        return result


class FallbackGitIndexBackend(GitIndexBackend):
    """Prefers native binary when present, falling back cleanly to Python."""

    def __init__(
        self,
        native_backend: Optional[NativeGitIndexBackend] = None,
        python_backend: Optional[PythonGitIndexBackend] = None,
    ) -> None:
        self._native = native_backend or NativeGitIndexBackend()
        self._python = python_backend or PythonGitIndexBackend()
        self.name = "native" if self._native.is_available() else "python"

    def is_available(self) -> bool:
        return True

    def parse_git_log(self, path: Path) -> Dict[str, List[str]]:
        if self._native.is_available():
            try:
                self.name = "native"
                return self._native.parse_git_log(path)
            except Exception as exc:
                LOG.warning("原生日志索引器失败，回退至 Python 解析器: %s", exc)
        self.name = "python"
        return self._python.parse_git_log(path)
