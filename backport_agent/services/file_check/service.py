# -*- coding: utf-8 -*-
"""FileCheckService with pluggable target-filtered scanner backend."""

import csv
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from backport_agent.core.models import FileCheckReport
from backport_agent.infra.fs_scanner import (
    FileScannerBackend,
    create_file_scanner,
)
from backport_agent.services.file_check.roots import (
    get_search_roots,
    resolve_roots,
)

RESULT_HEADERS = ("文件名", "状态", "命中数量", "命中路径")


def read_input_names(input_file: Path) -> List[str]:
    names: List[str] = []
    with input_file.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            name = line.strip()
            if name:
                names.append(name)
    return names


def join_paths(paths: Sequence[str]) -> str:
    if not paths:
        return "-"
    return "; ".join(paths)


def build_rows(
    names: Sequence[str], index: Dict[str, List[str]]
) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for name in names:
        matched_paths = index.get(name, [])
        rows.append(
            {
                "文件名": name,
                "状态": "FOUND" if matched_paths else "NOT_FOUND",
                "命中数量": str(len(matched_paths)),
                "命中路径": join_paths(matched_paths),
            }
        )
    return rows


def count_summary(rows: Iterable[Dict[str, str]]) -> Tuple[int, int, int]:
    total = 0
    found = 0
    for row in rows:
        total += 1
        if row.get("状态") == "FOUND":
            found += 1
    return total, found, total - found


def write_csv(
    rows: Sequence[Dict[str, str]],
    output_file: Path,
    headers: Sequence[str] = RESULT_HEADERS,
) -> None:
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(headers))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


class FileCheckService:
    """Domain service checking basename presence across system directories."""

    def __init__(self, scanner: Optional[FileScannerBackend] = None) -> None:
        self._default_scanner = scanner

    def check_files(
        self,
        names: Sequence[str],
        *,
        roots: Optional[Sequence[str]] = None,
        os_family: str = "auto",
        scanner_mode: str = "auto",
        csv_file: Optional[Path] = None,
    ) -> FileCheckReport:
        clean_names = [name.strip() for name in names if name and name.strip()]
        raw_roots = (
            list(roots)
            if roots is not None
            else list(get_search_roots(clean_names, os_family))
        )
        resolved_roots = resolve_roots(raw_roots)
        scanner = (
            self._default_scanner
            if (self._default_scanner is not None and scanner_mode == "auto")
            else create_file_scanner(scanner_mode)
        )
        target_set = set(clean_names)
        index, warnings = scanner.scan(resolved_roots, target_names=target_set)
        rows = build_rows(clean_names, index)
        total, found, not_found = count_summary(rows)

        written_csv: Optional[str] = None
        if csv_file is not None:
            write_csv(rows, csv_file)
            written_csv = str(csv_file)

        return FileCheckReport(
            total=total,
            found=found,
            not_found=not_found,
            roots=[str(r) for r in resolved_roots],
            warnings=warnings,
            results=rows,
            scanner=scanner.name,
            csv_file=written_csv,
        )
