# -*- coding: utf-8 -*-
"""Native accelerator binary discovery for Linux arm64 / amd64 and macOS."""

import os
import platform
import shutil
from pathlib import Path
from typing import Optional

ENV_NATIVE_BIN = "BACKPORT_CORE_BIN"

_ARCH_MAP = {
    "aarch64": "arm64",
    "arm64": "arm64",
    "x86_64": "amd64",
    "amd64": "amd64",
}


def current_platform_tag() -> str:
    """Return normalized '<os>-<arch>' tag, e.g. 'linux-arm64' or 'darwin-arm64'."""
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    arch = _ARCH_MAP.get(machine, machine)
    return f"{sys_name}-{arch}"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def find_native_binary(explicit_path: Optional[str] = None) -> Optional[Path]:
    """Locate a runnable backport-core native binary if available.

    Search order:
      1. explicit_path argument (if given)
      2. BACKPORT_CORE_BIN environment variable
      3. <repo_root>/native/bin/backport-core-<os>-<arch>
      4. <repo_root>/native/bin/backport-core
      5. 'backport-core' on PATH
    """
    candidates = []
    if explicit_path:
        candidates.append(Path(explicit_path))

    env_path = os.environ.get(ENV_NATIVE_BIN, "").strip()
    if env_path:
        candidates.append(Path(env_path))

    bin_dir = _repo_root() / "native" / "bin"
    candidates.append(bin_dir / f"backport-core-{current_platform_tag()}")
    candidates.append(bin_dir / "backport-core")

    for candidate in candidates:
        if candidate.is_file() and os.access(str(candidate), os.X_OK):
            return candidate

    on_path = shutil.which("backport-core")
    if on_path:
        return Path(on_path)

    return None
