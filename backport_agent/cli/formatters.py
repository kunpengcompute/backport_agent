# -*- coding: utf-8 -*-
"""Output formatting strategies: JSON, CJK-aligned tables, check lines, rewrite summaries."""

import json
import unicodedata
from typing import Any, Dict, Sequence


def display_width(text: str) -> int:
    """Compute terminal display width accounting for East Asian wide characters."""
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ("F", "W") else 1
    return width


def pad_cell(text: str, width: int) -> str:
    return text + (" " * max(0, width - display_width(text)))


def format_table(rows: Sequence[Dict[str, str]], headers: Sequence[str]) -> str:
    """Format rows into an ASCII-bordered table with CJK width alignment."""
    widths: Dict[str, int] = {}
    for header in headers:
        max_w = display_width(header)
        for row in rows:
            max_w = max(max_w, display_width(row.get(header, "")))
        widths[header] = max_w

    border = "+-" + "-+-".join("-" * widths[h] for h in headers) + "-+"
    header_line = "| " + " | ".join(pad_cell(h, widths[h]) for h in headers) + " |"
    lines = [border, header_line, border]
    for row in rows:
        lines.append(
            "| "
            + " | ".join(pad_cell(row.get(h, ""), widths[h]) for h in headers)
            + " |"
        )
    lines.append(border)
    return "\n".join(lines)


def format_json(payload: Any) -> str:
    """Render deterministic UTF-8 JSON string for stdout."""
    return json.dumps(payload, ensure_ascii=False, indent=2)


def format_check_line(row: Dict[str, Any], *, include_repo: bool = False) -> str:
    """Format a single `patch check` result row as 6-col or 7-col pipe text."""
    title = row.get("title", "")
    commit_id = row.get("commit_id", "")
    status = row.get("status", "")
    git_describe = row.get("git_describe", "")
    commit_time = row.get("commit_time", "")
    lines_changed = row.get("lines_changed")
    lines_text = "" if lines_changed is None else str(lines_changed)
    if include_repo:
        return (
            f"{title}|{row.get('repo', '')}|{commit_id}|{status}|"
            f"{git_describe}|{commit_time}|{lines_text}"
        )
    return f"{title}|{commit_id}|{status}|{git_describe}|{commit_time}|{lines_text}"


def format_rewrite_item(item: Dict[str, Any]) -> str:
    parts = [item["status"], f"line={item['line_no']}"]
    if item.get("reason"):
        parts.append(f"reason={item['reason']}")
    if item.get("target_hash"):
        parts.append(f"target={item['target_hash']}")
    if item.get("source"):
        parts.append(f"source={item['source']}")
    if item.get("source_hash"):
        parts.append(f"source_hash={item['source_hash']}")
    parts.append(f"title={item['title']}")
    return " ".join(parts)


def format_rewrite_summary(
    total: int, *, success: int = 0, failed: int = 0, would: int = 0
) -> str:
    parts = ["SUMMARY", f"total={total}"]
    if would:
        parts.append(f"would={would}")
    if success:
        parts.append(f"success={success}")
    parts.append(f"failed={failed}")
    return " ".join(parts)
