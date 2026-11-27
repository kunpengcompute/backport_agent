# -*- coding: utf-8 -*-
"""ExcelService with strict lazy loading of openpyxl."""

import logging
from copy import copy
from pathlib import Path
from time import monotonic
from typing import Any, Dict, List, Optional, Sequence, Set

from backport_agent.core.errors import DependencyError, ValidationError

SUPPORTED_SUFFIXES = (".xlsx", ".xlsm")
DEFAULT_PROGRESS_INTERVAL = 10000
COMMIT_INFO_HEADER = "Commit信息"
COMMIT_EXPORT_SEPARATOR = "    "

LOG = logging.getLogger(__name__)


def require_openpyxl() -> Any:
    """Lazily import openpyxl so CLI startup/help never pays openpyxl import cost."""
    try:
        import openpyxl
    except ImportError as exc:
        raise DependencyError(
            "缺少依赖 openpyxl，请先运行: python3 -m pip install -r requirements.txt"
        ) from exc
    return openpyxl


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def split_cell_value(value: Any) -> List[Any]:
    if value is None:
        return []
    if not isinstance(value, str):
        return [value]
    normalized = normalize_newlines(value)
    return [part for part in normalized.split("\n") if part.strip()]


def format_export_commit(value: Any) -> Optional[str]:
    fields = [field.strip() for field in str(value).replace("；", ";").split(";")]
    if len(fields) < 2:
        return None
    commit_hash, title = fields[0].lower(), fields[1]
    if (
        len(commit_hash) < 12
        or len(commit_hash) > 40
        or not all(ch in "0123456789abcdef" for ch in commit_hash)
        or not title
    ):
        return None
    return f"{commit_hash[:12]}{COMMIT_EXPORT_SEPARATOR}{title}"


def header_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def find_commit_info_column(
    worksheet: Any, max_column: int, header_name: str = COMMIT_INFO_HEADER
) -> Optional[int]:
    matched_columns: List[int] = []
    for col_idx in range(1, max_column + 1):
        if header_text(worksheet.cell(row=1, column=col_idx).value) == header_name:
            matched_columns.append(col_idx)
    if not matched_columns:
        return None
    if len(matched_columns) > 1:
        LOG.warning(
            "工作表存在多个 %s 表头: sheet=%s, columns=%s，使用第一个",
            header_name,
            worksheet.title,
            ",".join(str(col_idx) for col_idx in matched_columns),
        )
    return matched_columns[0]


def _copy_cell_format(source: Any, target: Any) -> None:
    if source is target:
        return
    target._style = copy(source._style)
    target.number_format = source.number_format
    target.alignment = copy(source.alignment)
    target.protection = copy(source.protection)
    target.hyperlink = copy(source.hyperlink) if source.hyperlink else None
    target.comment = copy(source.comment) if source.comment else None


def _copy_row_dimension(worksheet: Any, source_row: int, target_row: int) -> None:
    if source_row == target_row:
        return
    source_dimension = worksheet.row_dimensions[source_row]
    target_dimension = worksheet.row_dimensions[target_row]
    target_dimension.height = source_dimension.height
    target_dimension.hidden = source_dimension.hidden
    target_dimension.outlineLevel = source_dimension.outlineLevel
    target_dimension.collapsed = source_dimension.collapsed


def _value_for_part(parts: Sequence[Any], part_idx: int) -> Any:
    if part_idx < len(parts):
        return parts[part_idx]
    return None


def _copy_row_values_and_format(
    worksheet: Any,
    source_row: int,
    target_row: int,
    max_column: int,
    commit_column: Optional[int] = None,
    commit_parts: Optional[Sequence[Any]] = None,
    part_idx: int = 0,
) -> None:
    _copy_row_dimension(worksheet, source_row, target_row)
    for col_idx in range(1, max_column + 1):
        source = worksheet.cell(row=source_row, column=col_idx)
        target = worksheet.cell(row=target_row, column=col_idx)
        _copy_cell_format(source, target)
        if commit_parts is not None and col_idx == commit_column:
            target.value = _value_for_part(commit_parts, part_idx)
        else:
            target.value = source.value


def _should_log_progress(processed: int, total: int, interval: int) -> bool:
    if interval <= 0 or total <= 0:
        return False
    return processed % interval == 0 or processed == total


def _merge_stats(total: Dict[str, int], current: Dict[str, int]) -> None:
    for key, value in current.items():
        total[key] = total.get(key, 0) + value


def validate_input_excel_path(input_file: Path) -> Optional[str]:
    if not input_file.exists():
        return f"输入文件不存在: {input_file}"
    if not input_file.is_file():
        return f"输入路径不是普通文件: {input_file}"
    if input_file.suffix.lower() not in SUPPORTED_SUFFIXES:
        return f"不支持的输入格式，仅支持 .xlsx/.xlsm: {input_file}"
    return None


def validate_split_paths(input_file: Path, output_file: Path) -> Optional[str]:
    input_error = validate_input_excel_path(input_file)
    if input_error:
        return input_error
    if output_file.suffix.lower() not in SUPPORTED_SUFFIXES:
        return f"不支持的输出格式，仅支持 .xlsx/.xlsm: {output_file}"
    if output_file.parent and not output_file.parent.exists():
        return f"输出目录不存在: {output_file.parent}"
    return None


def validate_export_paths(input_file: Path, output_file: Path) -> Optional[str]:
    input_error = validate_input_excel_path(input_file)
    if input_error:
        return input_error
    if output_file.parent and not output_file.parent.exists():
        return f"输出目录不存在: {output_file.parent}"
    return None


class ExcelService:
    """Domain service for splitting Excel rows and exporting Commit信息 lists."""

    def split_worksheet(
        self,
        worksheet: Any,
        progress_interval: int = DEFAULT_PROGRESS_INTERVAL,
    ) -> Dict[str, int]:
        stats = {
            "rows_scanned": 0,
            "rows_split": 0,
            "rows_added": 0,
            "cells_split": 0,
        }
        max_row = worksheet.max_row
        max_column = worksheet.max_column
        commit_column = find_commit_info_column(worksheet, max_column)
        if commit_column is None:
            LOG.warning(
                "跳过工作表: sheet=%s, reason=未找到 %s 表头",
                worksheet.title,
                COMMIT_INFO_HEADER,
            )
            return stats

        data_rows = max(0, max_row - 1)
        split_rows: Dict[int, List[Any]] = {}
        started_at = monotonic()

        for row_idx in range(2, max_row + 1):
            stats["rows_scanned"] += 1
            commit_parts = split_cell_value(
                worksheet.cell(row=row_idx, column=commit_column).value
            )
            if len(commit_parts) > 1:
                rows_to_add = len(commit_parts) - 1
                split_rows[row_idx] = commit_parts
                stats["rows_split"] += 1
                stats["rows_added"] += rows_to_add
                stats["cells_split"] += 1

            if _should_log_progress(
                stats["rows_scanned"], data_rows, progress_interval
            ):
                LOG.info(
                    "扫描进度: sheet=%s, scanned=%d/%d, split_rows=%d, added_rows=%d, elapsed=%.1fs",
                    worksheet.title,
                    stats["rows_scanned"],
                    data_rows,
                    stats["rows_split"],
                    stats["rows_added"],
                    monotonic() - started_at,
                )

        if not split_rows:
            return stats

        rewrite_started_at = monotonic()
        added_after = 0
        rows_rewritten = 0
        for row_idx in range(max_row, 1, -1):
            commit_parts = split_rows.get(row_idx)
            rows_to_add = 0 if commit_parts is None else len(commit_parts) - 1
            added_before = stats["rows_added"] - added_after - rows_to_add
            target_start = row_idx + added_before

            if commit_parts is None:
                if target_start != row_idx:
                    _copy_row_values_and_format(
                        worksheet, row_idx, target_start, max_column
                    )
            else:
                for offset in range(len(commit_parts)):
                    _copy_row_values_and_format(
                        worksheet,
                        row_idx,
                        target_start + offset,
                        max_column,
                        commit_column,
                        commit_parts,
                        offset,
                    )

            added_after += rows_to_add
            rows_rewritten += 1
            if _should_log_progress(rows_rewritten, data_rows, progress_interval):
                LOG.info(
                    "重写进度: sheet=%s, source_rows=%d/%d, elapsed=%.1fs",
                    worksheet.title,
                    rows_rewritten,
                    data_rows,
                    monotonic() - rewrite_started_at,
                )

        return stats

    def split_workbook(
        self,
        input_file: Path,
        output_file: Path,
        *,
        progress_interval: int = DEFAULT_PROGRESS_INTERVAL,
    ) -> Dict[str, int]:
        error = validate_split_paths(input_file, output_file)
        if error:
            raise ValidationError(error)

        openpyxl = require_openpyxl()
        keep_vba = input_file.suffix.lower() == ".xlsm"
        workbook = openpyxl.load_workbook(str(input_file), keep_vba=keep_vba)

        stats = {
            "sheets": 0,
            "rows_scanned": 0,
            "rows_split": 0,
            "rows_added": 0,
            "cells_split": 0,
        }
        for worksheet in workbook.worksheets:
            stats["sheets"] += 1
            _merge_stats(stats, self.split_worksheet(worksheet, progress_interval))

        workbook.save(str(output_file))
        return stats

    def collect_commits(self, input_file: Path) -> Dict[str, Any]:
        error = validate_input_excel_path(input_file)
        if error:
            raise ValidationError(error)

        openpyxl = require_openpyxl()
        workbook = openpyxl.load_workbook(
            str(input_file), read_only=True, data_only=False
        )

        stats = {
            "sheets": 0,
            "sheets_skipped": 0,
            "rows_scanned": 0,
            "commits_exported": 0,
            "duplicates_skipped": 0,
            "invalid_commits_skipped": 0,
        }
        entries: List[str] = []
        seen: Set[str] = set()

        try:
            for worksheet in workbook.worksheets:
                stats["sheets"] += 1
                commit_column = find_commit_info_column(
                    worksheet, worksheet.max_column
                )
                if commit_column is None:
                    stats["sheets_skipped"] += 1
                    LOG.warning(
                        "跳过工作表: sheet=%s, reason=未找到 %s 表头",
                        worksheet.title,
                        COMMIT_INFO_HEADER,
                    )
                    continue

                for row_values in worksheet.iter_rows(
                    min_row=2,
                    max_row=worksheet.max_row,
                    max_col=commit_column,
                    values_only=True,
                ):
                    stats["rows_scanned"] += 1
                    if len(row_values) < commit_column:
                        continue
                    for part in split_cell_value(row_values[commit_column - 1]):
                        commit = format_export_commit(part)
                        if commit is None:
                            stats["invalid_commits_skipped"] += 1
                            continue
                        if commit in seen:
                            stats["duplicates_skipped"] += 1
                            continue
                        seen.add(commit)
                        entries.append(commit)
                        stats["commits_exported"] += 1
        finally:
            workbook.close()

        return {"commits": entries, "stats": stats}

    def export_commits(self, input_file: Path, output_file: Path) -> Dict[str, int]:
        error = validate_export_paths(input_file, output_file)
        if error:
            raise ValidationError(error)

        result = self.collect_commits(input_file)
        entries = result["commits"]
        stats = result["stats"]

        with output_file.open("w", encoding="utf-8", newline="\n") as handle:
            for entry in entries:
                handle.write(f"{entry}\n")
        return stats
