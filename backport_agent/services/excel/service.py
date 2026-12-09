# -*- coding: utf-8 -*-
"""ExcelService: patch-list cleaning (.xls/.xlsx/.xlsm), commit export, and legacy row split."""

import logging
import os
import re
import shutil
import tempfile
from copy import copy
from pathlib import Path
from time import monotonic
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from backport_agent.core.errors import BackportError, DependencyError, ValidationError

SUPPORTED_SUFFIXES = (".xlsx", ".xlsm")
INPUT_SUFFIXES = (".xls", ".xlsx", ".xlsm")
OUTPUT_SUFFIXES = (".xls", ".xlsx", ".xlsm", ".txt")
DEFAULT_PROGRESS_INTERVAL = 10000

COMMIT_INFO_HEADER = "Commit信息"
COMMIT_EXPORT_SEPARATOR = "    "
COMMIT_ID_HEADER = "commit id"
COMMIT_MSG_HEADER = "commit信息"
MODULE_INFO_HEADER = "版本模块"
AR_NUMBER_HEADER = "AR编号"
AR_SUB_NUMBER_HEADER = "AR子编号"

# 匹配一条 commit 记录的起始边界：4~40 位 hex id 后跟分号（git 短 hash 长度不固定）
COMMIT_BLOCK_START = re.compile(r"^\s*[0-9a-fA-F]{4,40};")
COMMIT_ID_HEX_PATTERN = re.compile(r"^[0-9a-fA-F]{4,40}$")
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC_PREFIX = b"PK"
XLS_MAX_ROWS = 65536
XLS_MAX_COLUMNS = 256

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


def require_xlrd() -> Any:
    """Lazily import xlrd only when reading legacy OLE2 .xls workbooks."""
    try:
        import xlrd
    except ImportError as exc:
        raise DependencyError(
            "读取 .xls 文件缺少依赖 xlrd，请先运行: python3 -m pip install xlrd"
        ) from exc
    return xlrd


def require_xlwt() -> Any:
    """Lazily import xlwt only when writing legacy .xls workbooks."""
    try:
        import xlwt
    except ImportError as exc:
        raise DependencyError(
            "写出 .xls 文件缺少依赖 xlwt，请先运行: python3 -m pip install xlwt"
        ) from exc
    return xlwt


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


def detect_book_kind(path: Path) -> str:
    """Detect workbook binary format by file magic: 'zip' (xlsx/xlsm), 'ole2' (xls), or 'other'."""
    with path.open("rb") as handle:
        head = handle.read(8)
    if head.startswith(ZIP_MAGIC_PREFIX):
        return "zip"
    if head.startswith(OLE2_MAGIC):
        return "ole2"
    return "other"


def _normalize_cell(value: Any) -> Any:
    """Normalize blank strings to None for empty checks and deduplication."""
    if isinstance(value, str) and value.strip() == "":
        return None
    return value


def _dedupe_value(value: Any) -> Any:
    return _normalize_cell(value)


def _find_header_index(headers: Sequence[Any], name: str) -> Optional[int]:
    target = name.strip()
    for idx, header in enumerate(headers):
        if header_text(header) == target:
            return idx
    return None


def split_commit_blocks(text: str) -> List[str]:
    """Split multi-commit Commit信息 text on 4~40-hex-char + semicolon boundaries.

    Lines not matching a boundary are joined as continuation lines of the
    current record. If no boundary appears in the entire cell, return the whole
    stripped content as a single block.
    """
    blocks: List[str] = []
    current: Optional[str] = None
    for line in text.split("\n"):
        if COMMIT_BLOCK_START.match(line):
            if current is not None:
                blocks.append(current)
            current = line
        elif current is not None:
            current = current + "\n" + line
    if current is not None:
        blocks.append(current)
    if not blocks and text.strip():
        blocks = [text.strip()]
    return blocks


def _clean_split_record(block: str) -> Tuple[Optional[str], Optional[str], List[str]]:
    """Split one block on ';': field 1 -> commit_id, field 2 -> commit_msg, rest discarded."""
    fields = [field.strip() for field in block.split(";")]
    commit_id = fields[0] if fields else ""
    commit_msg = fields[1] if len(fields) > 1 else ""
    discarded = fields[2:]
    return (
        commit_id or None,
        commit_msg or None,
        [field for field in discarded if field],
    )


def clean_sheet_rows(
    sheet_name: str,
    rows: List[List[Any]],
    seen: Set[Any],
) -> Optional[Tuple[List[Any], List[List[Any]]]]:
    """Clean one worksheet: split on hex; boundaries, merge wrapped rows, dedup by AR+commit.

    Replaces the `Commit信息` column with `commit id` and `commit信息` columns.
    Returns None when the worksheet is empty or lacks the `Commit信息` header.
    """
    if not rows:
        LOG.warning("跳过空工作表: sheet=%s", sheet_name)
        return None

    headers = list(rows[0])
    data_rows = rows[1:]
    commit_idx = _find_header_index(headers, COMMIT_INFO_HEADER)
    if commit_idx is None:
        LOG.warning(
            "跳过工作表: sheet=%s, reason=未找到 %s 表头",
            sheet_name,
            COMMIT_INFO_HEADER,
        )
        return None

    module_idx = _find_header_index(headers, MODULE_INFO_HEADER)
    ar_idx = _find_header_index(headers, AR_NUMBER_HEADER)
    ar_sub_idx = _find_header_index(headers, AR_SUB_NUMBER_HEADER)
    if ar_idx is None and ar_sub_idx is None:
        LOG.warning(
            "未找到 %s/%s 表头，仅按 commit信息 去重: sheet=%s",
            AR_NUMBER_HEADER,
            AR_SUB_NUMBER_HEADER,
            sheet_name,
        )

    out_headers = (
        headers[:commit_idx]
        + [COMMIT_ID_HEADER, COMMIT_MSG_HEADER]
        + headers[commit_idx + 1 :]
    )
    out_rows: List[List[Any]] = []

    def flush(row_no: int, row: List[Any], text: str) -> None:
        blocks = split_commit_blocks(text)
        has_boundary = any(
            COMMIT_BLOCK_START.match(line) for line in text.split("\n")
        )
        if not has_boundary:
            LOG.warning(
                "单元格未识别到 commit 边界(hex;)，整格按一条记录处理: "
                "sheet=%s, row=%d, preview=%r",
                sheet_name,
                row_no,
                text[:50],
            )

        ar_key = tuple(
            _dedupe_value(row[idx])
            for idx in (ar_idx, ar_sub_idx)
            if idx is not None
        )

        for block in blocks:
            commit_id, commit_msg, discarded = _clean_split_record(block)
            if discarded:
                LOG.warning(
                    "丢弃第3个及以后的分号字段: sheet=%s, row=%d, discarded=%r",
                    sheet_name,
                    row_no,
                    discarded,
                )
            if commit_id and not COMMIT_ID_HEX_PATTERN.match(commit_id):
                LOG.warning(
                    "commit id 非 4~40 位 hex，请检查输入格式: "
                    "sheet=%s, row=%d, id=%r",
                    sheet_name,
                    row_no,
                    commit_id,
                )
            out_row = (
                row[:commit_idx] + [commit_id, commit_msg] + row[commit_idx + 1 :]
            )
            key = ar_key + (_dedupe_value(commit_msg),)
            if key in seen:
                continue
            seen.add(key)
            out_rows.append(out_row)

    # Merge wrapped commit titles across consecutive spreadsheet rows:
    # a row whose Commit信息 does not start with a hex; boundary appends to pending.
    pending: Optional[Tuple[int, List[Any], str]] = None
    for row_no, raw_row in enumerate(data_rows, start=2):
        row = (list(raw_row) + [None] * len(headers))[: len(headers)]
        if module_idx is not None and isinstance(row[module_idx], str):
            row[module_idx] = row[module_idx].rstrip("\n")

        commit_value = row[commit_idx]
        if commit_value is None or str(commit_value).strip() == "":
            continue

        text = normalize_newlines(str(commit_value)).strip()
        if pending is not None and not COMMIT_BLOCK_START.match(text.split("\n")[0]):
            LOG.debug(
                "标题续行并入上一条记录: sheet=%s, row=%d, text=%r",
                sheet_name,
                row_no,
                text[:50],
            )
            p_row_no, p_row, p_text = pending
            pending = (p_row_no, p_row, p_text + "\n" + text)
            continue

        if pending is not None:
            flush(*pending)
        pending = (row_no, row, text)

    if pending is not None:
        flush(*pending)

    return out_headers, out_rows


def _safe_sheet_name(name: Any, used: Set[str]) -> str:
    """Generate a valid, unique Excel sheet name (<= 31 chars)."""
    cleaned = re.sub(r"[\[\]:*?/\\]", "_", str(name or "").strip())[:31]
    if not cleaned:
        cleaned = "Sheet"
    base = cleaned
    counter = 1
    while cleaned.lower() in used:
        suffix = f"_{counter}"
        cleaned = base[: 31 - len(suffix)] + suffix
        counter += 1
    used.add(cleaned.lower())
    return cleaned


def _format_commit_pair(
    commit_id: Any, commit_msg: Any
) -> Optional[Tuple[str, str]]:
    """Format (12-char lowercase hex hash, flattened single-line title) or None."""
    if commit_id is None or commit_msg is None:
        return None
    commit_id = str(commit_id).strip().lower()
    title = str(commit_msg).replace("\r", " ").replace("\n", " ").strip()
    if (
        len(commit_id) < 12
        or len(commit_id) > 40
        or not all(ch in "0123456789abcdef" for ch in commit_id)
        or not title
    ):
        return None
    return commit_id[:12], title


def _collect_commit_pairs(
    sheets_data: List[Tuple[str, List[Any], List[List[Any]]]],
) -> Tuple[List[Tuple[str, str]], int, int]:
    """Collect deduped (12-char hash, title) pairs; returns (pairs, invalid, duplicates)."""
    pairs: List[Tuple[str, str]] = []
    seen: Set[Tuple[str, str]] = set()
    invalid = 0
    duplicates = 0
    for _name, headers, rows in sheets_data:
        commit_id_idx = _find_header_index(headers, COMMIT_ID_HEADER)
        commit_msg_idx = _find_header_index(headers, COMMIT_MSG_HEADER)
        if commit_id_idx is None or commit_msg_idx is None:
            continue
        for row in rows:
            pair = _format_commit_pair(row[commit_id_idx], row[commit_msg_idx])
            if pair is None:
                invalid += 1
                continue
            if pair in seen:
                duplicates += 1
                continue
            seen.add(pair)
            pairs.append(pair)
    return pairs, invalid, duplicates


def _commit_dedupe_key(commit_id: Any, commit_msg: Any) -> Tuple[str, str]:
    """Commit-level dedup key for full table mode (truncates >=12-char hash; keeps short hashes)."""
    hid = str(commit_id).strip().lower() if commit_id is not None else ""
    if len(hid) >= 12:
        hid = hid[:12]
    title = ""
    if commit_msg is not None:
        title = (
            normalize_newlines(str(commit_msg))
            .replace("\n", " ")
            .replace("\t", " ")
            .strip()
        )
    return hid, title


def _dedupe_rows_by_commit(
    sheets_data: List[Tuple[str, List[Any], List[List[Any]]]],
) -> List[Tuple[str, List[Any], List[List[Any]]]]:
    """Deduplicate full-table rows by normalized (commit id, commit信息), keeping first row."""
    seen: Set[Tuple[str, str]] = set()
    result: List[Tuple[str, List[Any], List[List[Any]]]] = []
    for name, headers, rows in sheets_data:
        commit_id_idx = _find_header_index(headers, COMMIT_ID_HEADER)
        commit_msg_idx = _find_header_index(headers, COMMIT_MSG_HEADER)
        if commit_id_idx is None or commit_msg_idx is None:
            result.append((name, headers, rows))
            continue
        kept: List[List[Any]] = []
        for row in rows:
            key = _commit_dedupe_key(row[commit_id_idx], row[commit_msg_idx])
            if key in seen:
                continue
            seen.add(key)
            kept.append(row)
        result.append((name, headers, kept))
    return result


def _flatten_cell(value: Any) -> str:
    if value is None:
        return ""
    text = normalize_newlines(str(value))
    return text.replace("\n", " ").replace("\t", " ").strip()


def _read_clean_sheets_openpyxl(path: Path) -> List[Tuple[str, List[List[Any]]]]:
    """Read xlsx/xlsm (including .xls-named ZIP workbooks via temp copy) with openpyxl."""
    openpyxl = require_openpyxl()
    tmp_path: Optional[str] = None
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp_file:
            tmp_path = tmp_file.name
        shutil.copyfile(path, tmp_path)
        LOG.info(
            "输入扩展名为 %s 但内容为 xlsx/xlsm，已拷贝为临时文件读取", path.suffix
        )
    try:
        workbook = openpyxl.load_workbook(
            str(tmp_path or path), read_only=True, data_only=True
        )
    finally:
        if tmp_path is not None and os.path.exists(tmp_path):
            os.remove(tmp_path)

    sheets: List[Tuple[str, List[List[Any]]]] = []
    try:
        for worksheet in workbook.worksheets:
            rows = [
                [_normalize_cell(value) for value in row]
                for row in worksheet.iter_rows(values_only=True)
            ]
            sheets.append((worksheet.title, rows))
    finally:
        workbook.close()
    return sheets


def _read_clean_sheets_xls(path: Path) -> List[Tuple[str, List[List[Any]]]]:
    """Read legacy OLE2 .xls workbook with xlrd."""
    xlrd = require_xlrd()
    book = xlrd.open_workbook(str(path))
    sheets: List[Tuple[str, List[List[Any]]]] = []
    for worksheet in book.sheets():
        rows = [
            [
                _normalize_cell(worksheet.cell_value(r, c))
                for c in range(worksheet.ncols)
            ]
            for r in range(worksheet.nrows)
        ]
        sheets.append((worksheet.name, rows))
    return sheets


def read_clean_sheets(path: Path) -> List[Tuple[str, List[List[Any]]]]:
    """Read input workbook into [(sheet_name, rows), ...], selecting engine by file magic."""
    kind = detect_book_kind(path)
    if kind == "ole2":
        LOG.info("输入为真 .xls（OLE2）格式，使用 xlrd 读取: %s", path)
        return _read_clean_sheets_xls(path)
    if kind == "zip":
        return _read_clean_sheets_openpyxl(path)
    raise BackportError(
        f"无法识别文件格式（文件头既非 xlsx/xlsm 的 ZIP 头，也非 xls 的 OLE2 头）: {path}"
    )


def _write_clean_table_openpyxl(
    output_file: Path, sheets_data: List[Tuple[str, List[Any], List[List[Any]]]]
) -> None:
    openpyxl = require_openpyxl()
    if output_file.suffix.lower() == ".xlsm":
        LOG.warning("clean 输出不保留源文件宏，输出为无宏的 .xlsm 内容")
    workbook = openpyxl.Workbook()
    used: Set[str] = set()
    default_sheet = workbook.active
    for idx, (name, headers, rows) in enumerate(sheets_data):
        worksheet = default_sheet if idx == 0 else workbook.create_sheet()
        worksheet.title = _safe_sheet_name(name, used)
        worksheet.append(headers)
        for row in rows:
            worksheet.append(row)
    workbook.save(str(output_file))


def _write_clean_table_xls(
    output_file: Path, sheets_data: List[Tuple[str, List[Any], List[List[Any]]]]
) -> None:
    xlwt = require_xlwt()
    workbook = xlwt.Workbook()
    used: Set[str] = set()
    for name, headers, rows in sheets_data:
        if len(rows) + 1 > XLS_MAX_ROWS:
            raise BackportError(
                f"sheet {name} 行数超过 .xls 上限 {XLS_MAX_ROWS} 行，请改用 .xlsx 输出"
            )
        if len(headers) > XLS_MAX_COLUMNS:
            raise BackportError(
                f"sheet {name} 列数超过 .xls 上限 {XLS_MAX_COLUMNS} 列，请改用 .xlsx 输出"
            )
        worksheet = workbook.add_sheet(_safe_sheet_name(name, used))
        for row_no, row in enumerate([headers] + rows):
            for col_no, value in enumerate(row):
                if value is None:
                    continue
                if isinstance(value, (str, int, float)):
                    worksheet.write(row_no, col_no, value)
                else:
                    worksheet.write(row_no, col_no, str(value))
    workbook.save(str(output_file))


def _write_commits_txt(output_file: Path, pairs: List[Tuple[str, str]]) -> None:
    with output_file.open("w", encoding="utf-8", newline="\n") as handle:
        for commit_id, title in pairs:
            handle.write(f"{commit_id}{COMMIT_EXPORT_SEPARATOR}{title}\n")


def _write_commits_table_openpyxl(
    output_file: Path, pairs: List[Tuple[str, str]]
) -> None:
    openpyxl = require_openpyxl()
    if output_file.suffix.lower() == ".xlsm":
        LOG.warning("clean 输出不保留源文件宏，输出为无宏的 .xlsm 内容")
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "commits"
    worksheet.append([COMMIT_ID_HEADER, COMMIT_MSG_HEADER])
    for pair in pairs:
        worksheet.append(list(pair))
    workbook.save(str(output_file))


def _write_commits_table_xls(
    output_file: Path, pairs: List[Tuple[str, str]]
) -> None:
    xlwt = require_xlwt()
    if len(pairs) + 1 > XLS_MAX_ROWS:
        raise BackportError(
            f"行数超过 .xls 上限 {XLS_MAX_ROWS} 行，请改用 .xlsx 输出"
        )
    workbook = xlwt.Workbook()
    worksheet = workbook.add_sheet("commits")
    worksheet.write(0, 0, COMMIT_ID_HEADER)
    worksheet.write(0, 1, COMMIT_MSG_HEADER)
    for row_no, (commit_id, title) in enumerate(pairs, start=1):
        worksheet.write(row_no, 0, commit_id)
        worksheet.write(row_no, 1, title)
    workbook.save(str(output_file))


def _write_clean_table_txt(
    output_file: Path, sheets_data: List[Tuple[str, List[Any], List[List[Any]]]]
) -> None:
    line_seen: Set[str] = set()
    with output_file.open("w", encoding="utf-8", newline="\n") as handle:
        for _name, headers, rows in sheets_data:
            handle.write("\t".join(_flatten_cell(h) for h in headers) + "\n")
            for row in rows:
                line = "\t".join(_flatten_cell(v) for v in row)
                if line in line_seen:
                    continue
                line_seen.add(line)
                handle.write(line + "\n")


# --- Legacy in-place worksheet split helpers (preserved for `excel split` compatibility) ---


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


# --- Path validators ---


def validate_input_excel_path(
    input_file: Path, *, suffixes: Tuple[str, ...] = INPUT_SUFFIXES
) -> Optional[str]:
    if not input_file.exists():
        return f"输入文件不存在: {input_file}"
    if not input_file.is_file():
        return f"输入路径不是普通文件: {input_file}"
    if input_file.suffix.lower() not in suffixes:
        allowed = "/".join(suffixes)
        return f"不支持的输入格式，仅支持 {allowed}: {input_file}"
    return None


def validate_clean_paths(input_file: Path, output_file: Path) -> Optional[str]:
    input_error = validate_input_excel_path(input_file, suffixes=INPUT_SUFFIXES)
    if input_error:
        return input_error
    if output_file.suffix.lower() not in OUTPUT_SUFFIXES:
        return (
            f"不支持的输出格式，仅支持 .xls/.xlsx/.xlsm/.txt: {output_file}"
        )
    if output_file.parent and not output_file.parent.exists():
        return f"输出目录不存在: {output_file.parent}"
    return None


def validate_split_paths(input_file: Path, output_file: Path) -> Optional[str]:
    input_error = validate_input_excel_path(input_file, suffixes=SUPPORTED_SUFFIXES)
    if input_error:
        return input_error
    if output_file.suffix.lower() not in SUPPORTED_SUFFIXES:
        return f"不支持的输出格式，仅支持 .xlsx/.xlsm: {output_file}"
    if output_file.parent and not output_file.parent.exists():
        return f"输出目录不存在: {output_file.parent}"
    return None


def validate_export_paths(input_file: Path, output_file: Path) -> Optional[str]:
    input_error = validate_input_excel_path(input_file, suffixes=INPUT_SUFFIXES)
    if input_error:
        return input_error
    if output_file.parent and not output_file.parent.exists():
        return f"输出目录不存在: {output_file.parent}"
    return None


class ExcelService:
    """Domain service for Excel patch-list cleaning, commit export, and legacy row split."""

    def clean_workbook(
        self,
        input_file: Path,
        output_file: Path,
        *,
        commits_only: bool = False,
        commit_dedup: bool = False,
    ) -> Dict[str, Any]:
        """Clean patch-list workbook (.xls/.xlsx/.xlsm) and write Excel or text output."""
        error = validate_clean_paths(input_file, output_file)
        if error:
            raise ValidationError(error)

        started_at = monotonic()
        LOG.info("开始读取补丁清单: input=%s", input_file)
        sheets = read_clean_sheets(input_file)
        LOG.info(
            "读取完成: sheets=%d, elapsed=%.1fs", len(sheets), monotonic() - started_at
        )

        stats: Dict[str, Any] = {
            "sheets": len(sheets),
            "sheets_skipped": 0,
            "rows_scanned": 0,
            "rows_output": 0,
            "commits_exported": 0,
            "duplicates_skipped": 0,
            "invalid_commits_skipped": 0,
            "commits_only": bool(commits_only),
            "commit_dedup": bool(commit_dedup),
        }

        seen: Set[Any] = set()
        sheets_data: List[Tuple[str, List[Any], List[List[Any]]]] = []
        for name, rows in sheets:
            stats["rows_scanned"] += max(0, len(rows) - 1)
            result = clean_sheet_rows(name, rows, seen)
            if result is None:
                stats["sheets_skipped"] += 1
                continue
            out_headers, out_rows = result
            sheets_data.append((name, out_headers, out_rows))

        if commit_dedup and not commits_only:
            sheets_data = _dedupe_rows_by_commit(sheets_data)

        suffix = output_file.suffix.lower()
        if commits_only:
            pairs, invalid, duplicates = _collect_commit_pairs(sheets_data)
            stats["invalid_commits_skipped"] = invalid
            stats["duplicates_skipped"] = duplicates
            stats["commits_exported"] = len(pairs)
            stats["rows_output"] = len(pairs)
            if suffix == ".txt":
                _write_commits_txt(output_file, pairs)
            elif suffix == ".xls":
                _write_commits_table_xls(output_file, pairs)
            else:
                _write_commits_table_openpyxl(output_file, pairs)
        else:
            stats["rows_output"] = sum(len(rows) for _, _, rows in sheets_data)
            if suffix == ".txt":
                _write_clean_table_txt(output_file, sheets_data)
            elif suffix == ".xls":
                _write_clean_table_xls(output_file, sheets_data)
            else:
                _write_clean_table_openpyxl(output_file, sheets_data)

        LOG.info("清洗完成: output=%s, elapsed=%.1fs", output_file, monotonic() - started_at)
        return stats

    def collect_commits(self, input_file: Path) -> Dict[str, Any]:
        """Collect deduped `12-char-hash    title` commit lines from .xls/.xlsx/.xlsm."""
        error = validate_input_excel_path(input_file, suffixes=INPUT_SUFFIXES)
        if error:
            raise ValidationError(error)

        started_at = monotonic()
        LOG.info("开始读取补丁清单: input=%s, mode=collect-commits", input_file)
        sheets = read_clean_sheets(input_file)
        LOG.info(
            "读取完成: sheets=%d, elapsed=%.1fs", len(sheets), monotonic() - started_at
        )

        stats: Dict[str, int] = {
            "sheets": len(sheets),
            "sheets_skipped": 0,
            "rows_scanned": 0,
            "commits_exported": 0,
            "duplicates_skipped": 0,
            "invalid_commits_skipped": 0,
        }
        seen: Set[Any] = set()
        sheets_data: List[Tuple[str, List[Any], List[List[Any]]]] = []
        for name, rows in sheets:
            stats["rows_scanned"] += max(0, len(rows) - 1)
            result = clean_sheet_rows(name, rows, seen)
            if result is None:
                stats["sheets_skipped"] += 1
                continue
            out_headers, out_rows = result
            sheets_data.append((name, out_headers, out_rows))

        pairs, invalid, duplicates = _collect_commit_pairs(sheets_data)
        stats["invalid_commits_skipped"] = invalid
        stats["duplicates_skipped"] = duplicates
        stats["commits_exported"] = len(pairs)

        LOG.info(
            "全部收集完成: commits=%d, elapsed=%.1fs",
            len(pairs),
            monotonic() - started_at,
        )
        return {
            "commits": [
                f"{commit_id}{COMMIT_EXPORT_SEPARATOR}{title}"
                for commit_id, title in pairs
            ],
            "stats": stats,
        }

    def export_commits(self, input_file: Path, output_file: Path) -> Dict[str, int]:
        """Export patch_tool-compatible `12-char-hash    title` text lines."""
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
