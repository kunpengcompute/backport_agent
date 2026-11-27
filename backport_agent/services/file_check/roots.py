# -*- coding: utf-8 -*-
"""OS family root directory strategies for file presence checks."""

import os
import platform
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

DEFAULT_ROOTS = (
    "/lib",
    "/lib64",
    "/usr/lib",
    "/usr/lib64",
    "/usr/local/lib",
    "/bin",
    "/sbin",
    "/usr/bin",
    "/usr/sbin",
    "/usr/local/bin",
    "/vendor",
    "/system",
)

OS_FAMILY_CHOICES = ("auto", "generic", "debian", "rpm")

DEBIAN_OS_IDS = ("debian", "ubuntu", "linuxmint")
RPM_OS_IDS = (
    "almalinux",
    "centos",
    "fedora",
    "openeuler",
    "rhel",
    "rocky",
)
RPM_OS_LIKE_IDS = ("rhel", "fedora")

RPM_EXTRA_ROOTS = (
    "/usr/libexec",
    "/usr/local/lib64",
    "/lib/modules",
    "/usr/lib/modules",
)

KERNEL_SOURCE_SUFFIXES = (".h", ".c")
KERNEL_SRC_ROOT = Path("/usr/src")

DEBIAN_MULTIARCH_TRIPLETS = {
    "aarch64": "aarch64-linux-gnu",
    "arm64": "aarch64-linux-gnu",
    "armv6l": "arm-linux-gnueabihf",
    "armv7l": "arm-linux-gnueabihf",
    "i386": "i386-linux-gnu",
    "i486": "i386-linux-gnu",
    "i586": "i386-linux-gnu",
    "i686": "i386-linux-gnu",
    "ppc64le": "powerpc64le-linux-gnu",
    "s390x": "s390x-linux-gnu",
    "x86_64": "x86_64-linux-gnu",
}


def read_os_release(os_release_file: Path = Path("/etc/os-release")) -> Dict[str, str]:
    info: Dict[str, str] = {}
    try:
        with os_release_file.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                key, value = stripped.split("=", 1)
                info[key.strip()] = value.strip().strip("\"'")
    except OSError:
        return {}
    return info


def detect_os_family(os_release_file: Path = Path("/etc/os-release")) -> str:
    info = read_os_release(os_release_file)
    os_id = info.get("ID", "").lower()
    os_like_ids = set(info.get("ID_LIKE", "").lower().replace(",", " ").split())

    if os_id in DEBIAN_OS_IDS or os_like_ids.intersection(DEBIAN_OS_IDS):
        return "debian"
    if (
        os_id in RPM_OS_IDS
        or os_like_ids.intersection(RPM_OS_IDS)
        or os_like_ids.intersection(RPM_OS_LIKE_IDS)
    ):
        return "rpm"
    return "generic"


def dedupe_roots(raw_roots: Sequence[str]) -> Tuple[str, ...]:
    roots: List[str] = []
    seen: Set[str] = set()
    for raw in raw_roots:
        root = raw.strip()
        if not root:
            continue
        real_root = os.path.realpath(os.path.abspath(root))
        if real_root in seen:
            continue
        seen.add(real_root)
        roots.append(root)
    return tuple(roots)


def resolve_roots(raw_roots: Sequence[str]) -> List[Path]:
    return [Path(r) for r in dedupe_roots(raw_roots)]


def is_kernel_source_name(name: str) -> bool:
    return name.lower().endswith(KERNEL_SOURCE_SUFFIXES)


def has_kernel_source_names(names: Sequence[str]) -> bool:
    return any(is_kernel_source_name(name) for name in names)


def _existing_glob_dirs(root: Path, pattern: str) -> Tuple[str, ...]:
    if not root.exists() or not root.is_dir():
        return ()
    return tuple(str(path) for path in sorted(root.glob(pattern)) if path.is_dir())


def kernel_devel_roots(kernel_src_root: Path = KERNEL_SRC_ROOT) -> Tuple[str, ...]:
    release = platform.release()
    roots = (
        f"/lib/modules/{release}/build",
        f"/lib/modules/{release}/source",
    )
    roots += _existing_glob_dirs(kernel_src_root, "linux-headers-*")
    roots += _existing_glob_dirs(kernel_src_root / "kernels", "*")
    roots += _existing_glob_dirs(kernel_src_root, "linux-*")
    return dedupe_roots(roots)


class OSRootStrategy(ABC):
    """Strategy defining default filesystem roots for an OS family."""

    family: str = "generic"

    @abstractmethod
    def roots(self) -> Tuple[str, ...]:
        """Return deduplicated default search root strings."""


class GenericRootStrategy(OSRootStrategy):
    family = "generic"

    def roots(self) -> Tuple[str, ...]:
        return dedupe_roots(DEFAULT_ROOTS)


class DebianRootStrategy(OSRootStrategy):
    family = "debian"

    def _multiarch_triplet(self) -> Optional[str]:
        return DEBIAN_MULTIARCH_TRIPLETS.get(platform.machine().lower())

    def roots(self) -> Tuple[str, ...]:
        triplet = self._multiarch_triplet()
        extra: Tuple[str, ...] = ()
        if triplet:
            extra = (
                f"/lib/{triplet}",
                f"/usr/lib/{triplet}",
                f"/usr/local/lib/{triplet}",
            )
        return dedupe_roots(DEFAULT_ROOTS + extra)


class RpmRootStrategy(OSRootStrategy):
    family = "rpm"

    def roots(self) -> Tuple[str, ...]:
        return dedupe_roots(DEFAULT_ROOTS + RPM_EXTRA_ROOTS)


_STRATEGIES: Dict[str, OSRootStrategy] = {
    "generic": GenericRootStrategy(),
    "debian": DebianRootStrategy(),
    "rpm": RpmRootStrategy(),
}


def get_default_roots(os_family: str = "auto") -> Tuple[str, ...]:
    if os_family not in OS_FAMILY_CHOICES:
        raise ValueError(f"unsupported os family: {os_family}")
    resolved = detect_os_family() if os_family == "auto" else os_family
    return _STRATEGIES[resolved].roots()


def get_search_roots(
    names: Sequence[str], os_family: str = "auto"
) -> Tuple[str, ...]:
    default_roots = get_default_roots(os_family)
    if has_kernel_source_names(names):
        return dedupe_roots(kernel_devel_roots() + default_roots)
    return default_roots
