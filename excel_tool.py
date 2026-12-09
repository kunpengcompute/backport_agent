#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Excel 补丁清单清洗工具。

输入 .xls/.xlsx/.xlsm 补丁清单（按文件头自动识别格式），Commit信息 列
按 4~40位hex+分号 的边界拆成多条记录：第1段→commit id 列，第2段→
commit信息 列，第3个及以后的分号字段丢弃（有告警）；标题断行写在连续
表格行上的，续行并入上一条记录（其他列取首行的值）；空 Commit信息 行
删除；按 AR编号+AR子编号+commit信息 去重（保留首条）；版本模块列去
尾部换行；找不到 Commit信息 表头的工作表跳过并告警。

输出内容由 -c/--commits 参数决定，输出格式由 OUTPUT 扩展名决定：
  不加 -c：.xlsx/.xlsm/.xls 输出全量表格（保留所有列）；
           .txt 输出全量文本（每条记录一行，制表符分隔）
  加   -c：.xlsx/.xlsm/.xls 输出两列表格（commit id / commit信息）；
           .txt 输出 hash+标题 文本（一行一条 12位hash+四个空格+标题，
           可直接作为 patch_tool.py 输入）

可选 -d/--dedup：全量输出按 commit id + commit信息 去重（保留首条），
同一 commit 关联多个 AR 行时只保留第一条：
  python3 excel_tool.py INPUT OUTPUT.xlsx -d

两列内容为去重后的 commit 列表，文本和表格内容相同：
  python3 excel_tool.py INPUT OUTPUT.txt -c
  python3 excel_tool.py INPUT OUTPUT.xlsx -c

全量导出：
  python3 excel_tool.py INPUT OUTPUT.xlsx
  python3 excel_tool.py INPUT OUTPUT.txt
"""

import argparse
import logging
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from time import monotonic
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


INPUT_SUFFIXES = (".xls", ".xlsx", ".xlsm")
OUTPUT_SUFFIXES = (".xls", ".xlsx", ".xlsm", ".txt")
COMMIT_INFO_HEADER = "Commit信息"
COMMIT_EXPORT_SEPARATOR = "    "
COMMIT_ID_HEADER = "commit id"
COMMIT_MSG_HEADER = "commit信息"
MODULE_INFO_HEADER = "版本模块"
AR_NUMBER_HEADER = "AR编号"
AR_SUB_NUMBER_HEADER = "AR子编号"
# 匹配一条commit记录的起始边界：4~40位hex id后跟分号（git短hash长度不固定）
COMMIT_BLOCK_START = re.compile(r"^\s*[0-9a-fA-F]{4,40};")
COMMIT_ID_HEX_PATTERN = re.compile(r"^[0-9a-fA-F]{4,40}$")
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC_PREFIX = b"PK"
XLS_MAX_ROWS = 65536
XLS_MAX_COLUMNS = 256

LOG = logging.getLogger(__name__)


def _require_openpyxl() -> Any:
    """延迟导入 openpyxl，避免 --help 依赖运行时包。"""
    try:
        import openpyxl
    except ImportError:
        raise RuntimeError(
            "缺少依赖 openpyxl，请先运行: python3 -m pip install -r requirements.txt"
        )
    return openpyxl


def _normalize_newlines(text: str) -> str:
    """将不同换行符归一为 \\n。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _header_text(value: Any) -> str:
    """返回用于表头匹配的文本。"""
    if value is None:
        return ""
    return str(value).strip()


def collect_commits(input_file: Path) -> Dict[str, Any]:
    """从 Commit信息 列收集 patch_tool.py 可读取的 commit 列表。

    与清洗流程共用读取和边界拆分逻辑（支持 .xls/.xlsx/.xlsm 输入），
    输出行已按内容去重并跳过无效项。
    """
    started_at = monotonic()
    LOG.info("开始读取补丁清单: input=%s, mode=collect-commits", input_file)
    sheets = _read_clean_sheets(input_file)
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
            "{0}{1}{2}".format(commit_id, COMMIT_EXPORT_SEPARATOR, title)
            for commit_id, title in pairs
        ],
        "stats": stats,
    }


def export_commits(input_file: Path, output_file: Path) -> Dict[str, int]:
    """从 Commit信息 列导出 patch_tool.py 可读取的文本列表。"""
    result = collect_commits(input_file)
    entries = result["commits"]
    stats = result["stats"]

    output_started_at = monotonic()
    LOG.info("开始写出 commit 列表: output=%s", output_file)
    with output_file.open("w", encoding="utf-8", newline="\n") as f:
        for entry in entries:
            f.write("{0}\n".format(entry))

    LOG.info(
        "写出 commit 列表完成: output=%s, commits=%d, elapsed=%.1fs",
        output_file,
        stats["commits_exported"],
        monotonic() - output_started_at,
    )
    return stats


# ======================================
# clean 清洗
# ======================================

def _require_xlrd() -> Any:
    """延迟导入 xlrd，仅读取真 .xls（OLE2）文件时需要。"""
    try:
        import xlrd
    except ImportError:
        raise RuntimeError(
            "读取 .xls 文件缺少依赖 xlrd，请先运行: "
            "python3 -m pip install xlrd"
        )
    return xlrd


def _require_xlwt() -> Any:
    """延迟导入 xlwt，仅写出 .xls 文件时需要。"""
    try:
        import xlwt
    except ImportError:
        raise RuntimeError(
            "写出 .xls 文件缺少依赖 xlwt，请先运行: "
            "python3 -m pip install xlwt"
        )
    return xlwt


def _detect_book_kind(path: Path) -> str:
    """按文件头识别真实格式：zip(xlsx/xlsm) / ole2(真xls) / other。"""
    with path.open("rb") as f:
        head = f.read(8)
    if head.startswith(ZIP_MAGIC_PREFIX):
        return "zip"
    if head.startswith(OLE2_MAGIC):
        return "ole2"
    return "other"


def _normalize_cell(value: Any) -> Any:
    """规范化单元格值：空串统一为 None，便于空值判断与去重。"""
    if isinstance(value, str) and value.strip() == "":
        return None
    return value


def _read_clean_sheets_openpyxl(path: Path) -> List[Tuple[str, List[List[Any]]]]:
    """用 openpyxl 读取 xlsx/xlsm（含扩展名为 .xls 但实为 xlsx 的文件）。

    openpyxl 按扩展名校验格式，.xls 扩展名的 xlsx 内容需拷贝为临时
    .xlsx 再读取（与原 patch_upstream.py ensure_readable 行为一致）。
    """
    openpyxl = _require_openpyxl()
    tmp_path: Optional[str] = None
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        with tempfile.NamedTemporaryFile(
            suffix=".xlsx", delete=False
        ) as tmp_file:
            tmp_path = tmp_file.name
        shutil.copyfile(path, tmp_path)
        LOG.info("输入扩展名为 %s 但内容为 xlsx/xlsm，已拷贝为临时文件读取", path.suffix)
    try:
        workbook = openpyxl.load_workbook(
            str(tmp_path or path), read_only=True, data_only=True
        )
    finally:
        if tmp_path is not None:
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
    """用 xlrd 读取真 .xls（OLE2）文件。"""
    xlrd = _require_xlrd()
    book = xlrd.open_workbook(str(path))
    sheets: List[Tuple[str, List[List[Any]]]] = []
    for worksheet in book.sheets():
        rows = [
            [_normalize_cell(worksheet.cell_value(r, c)) for c in range(worksheet.ncols)]
            for r in range(worksheet.nrows)
        ]
        sheets.append((worksheet.name, rows))
    return sheets


def _read_clean_sheets(path: Path) -> List[Tuple[str, List[List[Any]]]]:
    """读取清洗输入为 (表名, 行列表) 列表；按文件头选择读取引擎。"""
    kind = _detect_book_kind(path)
    if kind == "ole2":
        LOG.info("输入为真 .xls（OLE2）格式，使用 xlrd 读取: %s", path)
        return _read_clean_sheets_xls(path)
    if kind == "zip":
        return _read_clean_sheets_openpyxl(path)
    raise RuntimeError(
        "无法识别文件格式（文件头既非 xlsx/xlsm 的 ZIP 头，也非 xls 的 "
        "OLE2 头）: {0}".format(path)
    )


def split_commit_blocks(text: str) -> List[str]:
    """将 Commit信息 中的多条 commit 拆分为独立块。

    以 4~40 位 hex commit id + 分号作为每条记录的边界；不匹配边界的
    行视为上一条记录的续行（标题内含换行不会误拆）。整格无边界时
    按原内容整体返回一条。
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
    """按分号拆一条记录：第1段→commit id，第2段→commit信息，其余丢弃。

    返回 (commit_id, commit_msg, discarded_fields)。
    """
    fields = [field.strip() for field in block.split(";")]
    commit_id = fields[0] if fields else ""
    commit_msg = fields[1] if len(fields) > 1 else ""
    discarded = fields[2:]
    return (
        commit_id or None,
        commit_msg or None,
        [field for field in discarded if field],
    )


def _dedupe_value(value: Any) -> Any:
    """去重键取值：空串归一为 None，使缺失值与 pandas 行为一致。"""
    return _normalize_cell(value)


def _find_header_index(headers: List[Any], name: str) -> Optional[int]:
    """按表头文本查找列下标（首个匹配）。"""
    target = name.strip()
    for idx, header in enumerate(headers):
        if _header_text(header) == target:
            return idx
    return None


def clean_sheet_rows(
    sheet_name: str,
    rows: List[List[Any]],
    seen: Set[Any],
) -> Optional[Tuple[List[Any], List[List[Any]]]]:
    """清洗单个工作表，返回 (输出表头, 输出行)；无 Commit信息 表头时返回 None。

    输出表头将 Commit信息 位置替换为 commit id / commit信息 两列，
    其余列及顺序保持不变（与原 patch_upstream.py clean 输出一致）。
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
        + headers[commit_idx + 1:]
    )
    out_rows: List[List[Any]] = []

    def flush(row_no: int, row: List[Any], text: str) -> None:
        """把一条（可能含多条边界块的）记录文本按当前行上下文落盘。"""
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
            out_row = row[:commit_idx] + [commit_id, commit_msg] + row[commit_idx + 1:]
            key = ar_key + (_dedupe_value(commit_msg),)
            if key in seen:
                continue
            seen.add(key)
            out_rows.append(out_row)

    # 一条 commit 记录可能跨多个表格行（标题断行写在连续行上，最后一行
    # 带 ;日期;行数 后缀）：边界行开启一条待落盘记录，非边界行把文本并入
    # 该记录，直到出现下一个边界行或工作表结束才落盘。其他列取首行的值。
    pending: Optional[Tuple[int, List[Any], str]] = None
    for row_no, raw_row in enumerate(data_rows, start=2):
        row = (list(raw_row) + [None] * len(headers))[: len(headers)]
        if module_idx is not None and isinstance(row[module_idx], str):
            row[module_idx] = row[module_idx].rstrip("\n")

        commit_value = row[commit_idx]
        if commit_value is None or str(commit_value).strip() == "":
            continue

        text = _normalize_newlines(str(commit_value)).strip()
        if pending is not None and not COMMIT_BLOCK_START.match(
            text.split("\n")[0]
        ):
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
    """生成合法且唯一的 sheet 名（xls/xlsx 通用约束）。"""
    cleaned = re.sub(r"[\[\]:*?/\\]", "_", str(name or "").strip())[:31]
    if not cleaned:
        cleaned = "Sheet"
    base = cleaned
    counter = 1
    while cleaned.lower() in used:
        suffix = "_{0}".format(counter)
        cleaned = base[: 31 - len(suffix)] + suffix
        counter += 1
    used.add(cleaned.lower())
    return cleaned


def _write_clean_table_openpyxl(
    output_file: Path, sheets_data: List[Tuple[str, List[Any], List[List[Any]]]]
) -> None:
    """用 openpyxl 写出 .xlsx/.xlsm（新建工作簿，仅写值，不保留宏）。"""
    openpyxl = _require_openpyxl()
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
    """用 xlwt 写出 .xls（上限 65536 行 / 256 列）。"""
    xlwt = _require_xlwt()
    workbook = xlwt.Workbook()
    used: Set[str] = set()
    for name, headers, rows in sheets_data:
        if len(rows) + 1 > XLS_MAX_ROWS:
            raise RuntimeError(
                "sheet {0} 行数超过 .xls 上限 {1} 行，请改用 .xlsx 输出".format(
                    name, XLS_MAX_ROWS
                )
            )
        if len(headers) > XLS_MAX_COLUMNS:
            raise RuntimeError(
                "sheet {0} 列数超过 .xls 上限 {1} 列，请改用 .xlsx 输出".format(
                    name, XLS_MAX_COLUMNS
                )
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


def _format_commit_pair(commit_id: Any, commit_msg: Any) -> Optional[Tuple[str, str]]:
    """整理成 (12位小写hash, 标题) 对；校验失败返回 None。

    标题内部换行会压成空格，保证文本输出始终一行一条（patch_tool 可直接读取）。
    """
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
    """收集去重后的 (12位hash, 标题) 对，返回 (pairs, 无效跳过数, 重复跳过数)。"""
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
    """全量模式 commit 级去重键：hash 归一小写并截 12 位（不足 12 位原样），
    标题压平换行/制表符。"""
    hid = str(commit_id).strip().lower() if commit_id is not None else ""
    if len(hid) >= 12:
        hid = hid[:12]
    title = ""
    if commit_msg is not None:
        title = (
            _normalize_newlines(str(commit_msg))
            .replace("\n", " ")
            .replace("\t", " ")
            .strip()
        )
    return hid, title


def _dedupe_rows_by_commit(
    sheets_data: List[Tuple[str, List[Any], List[List[Any]]]],
) -> List[Tuple[str, List[Any], List[List[Any]]]]:
    """全量行按 (commit id, commit信息) 去重，保留首条。

    键与 -c 两列输出一致（hash 截 12 位 + 标题压平），不足 12 位的 hash
    原样参与去重，不丢行。
    """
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


def _write_commits_txt(output_file: Path, pairs: List[Tuple[str, str]]) -> None:
    """写出 12 位 hash + 四个空格 + title 文本（patch_tool 可直接读取）。"""
    with output_file.open("w", encoding="utf-8", newline="\n") as f:
        for commit_id, title in pairs:
            f.write(
                "{0}{1}{2}\n".format(commit_id, COMMIT_EXPORT_SEPARATOR, title)
            )


def _write_commits_table_openpyxl(
    output_file: Path, pairs: List[Tuple[str, str]]
) -> None:
    """用 openpyxl 写出两列 commit 表格（.xlsx/.xlsm，单 sheet）。"""
    openpyxl = _require_openpyxl()
    if output_file.suffix.lower() == ".xlsm":
        LOG.warning("clean 输出不保留源文件宏，输出为无宏的 .xlsm 内容")
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "commits"
    worksheet.append([COMMIT_ID_HEADER, COMMIT_MSG_HEADER])
    for pair in pairs:
        worksheet.append(list(pair))
    workbook.save(str(output_file))


def _write_commits_table_xls(output_file: Path, pairs: List[Tuple[str, str]]) -> None:
    """用 xlwt 写出两列 commit 表格（.xls，单 sheet，上限 65536 行）。"""
    xlwt = _require_xlwt()
    if len(pairs) + 1 > XLS_MAX_ROWS:
        raise RuntimeError(
            "行数超过 .xls 上限 {0} 行，请改用 .xlsx 输出".format(XLS_MAX_ROWS)
        )
    workbook = xlwt.Workbook()
    worksheet = workbook.add_sheet("commits")
    worksheet.write(0, 0, COMMIT_ID_HEADER)
    worksheet.write(0, 1, COMMIT_MSG_HEADER)
    for row_no, (commit_id, title) in enumerate(pairs, start=1):
        worksheet.write(row_no, 0, commit_id)
        worksheet.write(row_no, 1, title)
    workbook.save(str(output_file))


def _flatten_cell(value: Any) -> str:
    """单元格值压平成单行文本：换行/制表符压成空格。"""
    if value is None:
        return ""
    text = _normalize_newlines(str(value))
    return text.replace("\n", " ").replace("\t", " ").strip()


def _write_clean_table_txt(
    output_file: Path, sheets_data: List[Tuple[str, List[Any], List[List[Any]]]]
) -> None:
    """写出全量文本：每条记录一行，制表符分隔。

    单元格内的换行/制表符压成空格；内容相同的行只保留首条。
    """
    line_seen: Set[str] = set()
    with output_file.open("w", encoding="utf-8", newline="\n") as f:
        for _name, headers, rows in sheets_data:
            f.write("{0}\n".format("\t".join(_flatten_cell(h) for h in headers)))
            for row in rows:
                line = "\t".join(_flatten_cell(v) for v in row)
                if line in line_seen:
                    continue
                line_seen.add(line)
                f.write("{0}\n".format(line))


def clean_workbook(
    input_file: Path,
    output_file: Path,
    commits_only: bool = False,
    commit_dedup: bool = False,
) -> None:
    """清洗主流程：读取 → 拆分/去重 → 按输出格式写盘。

    commits_only=True 只输出 commit id / commit信息 两列（去重后的 commit
    列表）；False 输出全量，commit_dedup=True 时全量再按 commit id +
    commit信息 去重（保留首条）。输出格式由扩展名决定：.txt 为文本，
    .xls/.xlsx/.xlsm 为 Excel 表格。
    """
    started_at = monotonic()
    LOG.info("开始读取补丁清单: input=%s", input_file)
    sheets = _read_clean_sheets(input_file)
    LOG.info(
        "读取完成: sheets=%d, elapsed=%.1fs", len(sheets), monotonic() - started_at
    )

    seen: Set[Any] = set()
    sheets_data: List[Tuple[str, List[Any], List[List[Any]]]] = []
    for name, rows in sheets:
        result = clean_sheet_rows(name, rows, seen)
        if result is None:
            continue
        out_headers, out_rows = result
        sheets_data.append((name, out_headers, out_rows))

    if commit_dedup and not commits_only:
        sheets_data = _dedupe_rows_by_commit(sheets_data)

    suffix = output_file.suffix.lower()
    if commits_only:
        pairs, _invalid, _duplicates = _collect_commit_pairs(sheets_data)
        if suffix == ".txt":
            _write_commits_txt(output_file, pairs)
        elif suffix == ".xls":
            _write_commits_table_xls(output_file, pairs)
        else:
            _write_commits_table_openpyxl(output_file, pairs)
    elif suffix == ".txt":
        _write_clean_table_txt(output_file, sheets_data)
    elif suffix == ".xls":
        _write_clean_table_xls(output_file, sheets_data)
    else:
        _write_clean_table_openpyxl(output_file, sheets_data)

    LOG.info("清洗完成: output=%s, elapsed=%.1fs", output_file, monotonic() - started_at)


def _validate_paths(input_file: Path, output_file: Path) -> Optional[str]:
    """校验输入输出路径（输入 .xls/.xlsx/.xlsm，输出 .xls/.xlsx/.xlsm/.txt）。

    输出内容（全量/两列）由 -c 参数决定，与扩展名无关，四种输出后缀都合法。
    """
    if not input_file.exists():
        return "输入文件不存在: {0}".format(input_file)
    if not input_file.is_file():
        return "输入路径不是普通文件: {0}".format(input_file)
    if input_file.suffix.lower() not in INPUT_SUFFIXES:
        return "不支持的输入格式，仅支持 .xls/.xlsx/.xlsm: {0}".format(input_file)
    if output_file.suffix.lower() not in OUTPUT_SUFFIXES:
        return (
            "不支持的输出格式，仅支持 .xls/.xlsx/.xlsm/.txt: {0}".format(output_file)
        )
    if output_file.parent and not output_file.parent.exists():
        return "输出目录不存在: {0}".format(output_file.parent)
    return None


def build_parser(prog: Optional[str] = None) -> argparse.ArgumentParser:
    """构造命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "清洗补丁清单：默认输出全量，加 -c 只输出 commit 两列；"
            "文本还是 Excel 由 OUTPUT 扩展名决定"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("input", metavar="INPUT", help="输入补丁清单（.xls/.xlsx/.xlsm）")
    parser.add_argument(
        "output",
        metavar="OUTPUT",
        help="输出文件：.xlsx/.xlsm/.xls=Excel 表格，.txt=文本",
    )
    parser.add_argument(
        "-c",
        "--commits",
        dest="commits",
        action="store_true",
        help="只输出 commit id / commit信息 两列（默认输出全量）",
    )
    parser.add_argument(
        "-d",
        "--dedup",
        dest="dedup",
        action="store_true",
        help="全量输出按 commit id + commit信息 去重（保留首条），默认不去重",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="输出 debug 日志",
    )
    return parser


def _configure_logging(verbose: bool) -> None:
    """初始化日志。"""
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
    )


def cmd_clean(args: argparse.Namespace) -> int:
    """执行清洗命令（默认输出全量，-c/--commits 只输出 commit 两列）。"""
    input_file = Path(args.input)
    output_file = Path(args.output)

    error = _validate_paths(input_file, output_file)
    if error:
        print("错误: {0}".format(error), file=sys.stderr)
        return 1

    try:
        clean_workbook(
            input_file,
            output_file,
            commits_only=args.commits,
            commit_dedup=args.dedup,
        )
    except RuntimeError as exc:
        print("错误: {0}".format(exc), file=sys.stderr)
        return 1
    except OSError as exc:
        print("错误: 无法处理补丁清单: {0}".format(exc), file=sys.stderr)
        return 1

    print("输出文件: {0}".format(output_file))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """程序入口。"""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    args = build_parser(prog=Path(sys.argv[0]).name).parse_args(raw_args)
    _configure_logging(args.verbose)
    return cmd_clean(args)


if __name__ == "__main__":
    sys.exit(main())
