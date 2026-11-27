# -*- coding: utf-8 -*-
"""Pure parsing and sorting utilities for patch workflows."""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_INPUT_HASH_TITLE_RE = re.compile(r"^([0-9a-fA-F]{7,40})\s+(.*\S.*)$")
_INPUT_HASH_ONLY_RE = re.compile(r"^[0-9a-fA-F]{10,40}$")
_VALID_HASH_RE = re.compile(r"^[0-9a-f]{7,40}$")
_DESCRIBE_DIST_RE = re.compile(r"^(.+)-(\d+)-g[0-9a-f]+(?:-.+)?$")


def parse_oneline_line(line: str) -> Tuple[Optional[str], str]:
    """Parse 'hash title...' into (hash, title)."""
    parts = line.split(None, 1)
    if not parts:
        return None, ""
    return parts[0], (parts[1].strip() if len(parts) > 1 else "")


def is_valid_commit_hash(value: Optional[str]) -> bool:
    """Return True if value is a 7-40 character hexadecimal commit hash."""
    return bool(value and _VALID_HASH_RE.match(value.lower()))


def parse_repo_prefixed_input_line(
    line: str, repo_names: Set[str]
) -> Tuple[Optional[str], str]:
    """Parse optional 'repo<TAB>patch line' prefix when repo_name is configured."""
    stripped = line.strip()
    if "\t" not in stripped:
        return None, stripped
    maybe_repo, rest = stripped.split("\t", 1)
    maybe_repo = maybe_repo.strip()
    rest = rest.strip()
    if maybe_repo in repo_names and rest:
        return maybe_repo, rest
    return None, stripped


def parse_input_line(line: str) -> Tuple[Optional[str], str]:
    """Parse an input line as 'hash title', pure hash (>=10 hex), or pure title."""
    stripped = line.strip()
    match = _INPUT_HASH_TITLE_RE.match(stripped)
    if match:
        return match.group(1).lower(), match.group(2).strip()
    if _INPUT_HASH_ONLY_RE.fullmatch(stripped):
        return stripped.lower(), ""
    return None, stripped


def parse_check_output_line(line: str) -> Optional[Tuple[str, str, str]]:
    """Parse legacy 5-column or current 6-column `check` output lines.

    Splits from the right so commit titles containing '|' remain intact.
    Returns (commit_id, title, status) or None if not in check format.
    """
    tokens = line.strip().split("|")
    for tail_fields in (3, 2):
        if len(tokens) < tail_fields + 3:
            continue
        status_idx = len(tokens) - tail_fields - 1
        status = tokens[status_idx].strip()
        if status not in ("Y", "N"):
            continue
        commit_id = tokens[status_idx - 1].strip()
        title = "|".join(tokens[: status_idx - 1]).strip()
        return (commit_id, title, status)
    return None


def natural_sort_key(text: str) -> Tuple[Tuple[int, Any], ...]:
    """Natural sort key (e.g. v6.6 < v6.10)."""
    key: List[Tuple[int, Any]] = []
    for part in re.split(r"(\d+)", text.lower()):
        if not part:
            continue
        if part.isdigit():
            key.append((0, int(part)))
        else:
            key.append((1, part))
    return tuple(key)


def parse_describe_order(
    describe: str,
) -> Optional[Tuple[Tuple[Tuple[int, Any], ...], int]]:
    """Extract (tag_key, distance) from git describe output."""
    if not describe:
        return None

    desc = describe.strip()
    match = _DESCRIBE_DIST_RE.match(desc.lower())
    if match:
        return (natural_sort_key(match.group(1)), int(match.group(2)))

    if _VALID_HASH_RE.fullmatch(desc.lower()):
        return None

    return (natural_sort_key(desc), 0)


def load_check_repos_file(path: str) -> List[Dict[str, Any]]:
    """Load and validate multi-repo JSON config array."""
    p = Path(path)
    with p.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError("repos-file 必须是 JSON 数组")
    repos: List[Dict[str, Any]] = []
    for idx, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"repos-file 第 {idx} 项必须是对象")
        name = str(item.get("name", "")).strip()
        repo_path = str(item.get("path", "")).strip()
        branch_value = item.get("branch")
        branch = None if branch_value is None else str(branch_value).strip()
        if not name:
            raise ValueError(f"repos-file 第 {idx} 项缺少 name")
        if not repo_path:
            raise ValueError(f"repos-file 第 {idx} 项缺少 path")
        repos.append({"name": name, "path": repo_path, "branch": branch or None})
    return repos


def normalize_check_repos(
    repo: str,
    branch: Optional[str],
    repos: Optional[Sequence[Dict[str, Any]]],
) -> List[Dict[str, Optional[str]]]:
    """Normalize single-repo or multi-repo config into a uniform list."""
    if repos is None:
        return [{"name": "default", "path": repo, "branch": branch}]

    normalized: List[Dict[str, Optional[str]]] = []
    seen: Set[str] = set()
    for idx, item in enumerate(repos, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"repos 第 {idx} 项必须是对象")
        name = str(item.get("name", "")).strip()
        path_value = str(item.get("path", "")).strip()
        branch_value = item.get("branch")
        if branch_value is None or str(branch_value).strip() == "":
            branch_value = branch
        repo_branch = None if branch_value is None else str(branch_value).strip()
        if not name:
            raise ValueError(f"repos 第 {idx} 项缺少 name")
        if name in seen:
            raise ValueError(f"repos 中存在重复 name: {name}")
        if not path_value:
            raise ValueError(f"repos 第 {idx} 项缺少 path")
        seen.add(name)
        normalized.append(
            {
                "name": name,
                "path": path_value,
                "branch": repo_branch or None,
            }
        )
    if not normalized:
        raise ValueError("repos 不能为空")
    return normalized


def parse_check_input_entries(
    input_lines: Sequence[str],
    repo_names: Set[str],
) -> List[Dict[str, Optional[str]]]:
    """Parse check input lines with optional repo<TAB> prefix."""
    entries: List[Dict[str, Optional[str]]] = []
    for line in input_lines:
        stripped = line.strip()
        if not stripped:
            continue
        repo_name, payload = parse_repo_prefixed_input_line(stripped, repo_names)
        src_hash, title = parse_input_line(payload)
        if title or src_hash:
            entries.append({"repo": repo_name, "hash": src_hash, "title": title})
    return entries


def parse_cherry_pick_entries(
    input_lines: Sequence[str],
) -> Tuple[List[Tuple[str, str]], int]:
    """Parse cherry-pick lines (check 5/6-column output or 'hash [title]').

    Returns (entries, skipped_not_merged).
    """
    entries: List[Tuple[str, str]] = []
    skipped_not_merged = 0
    for line in input_lines:
        stripped = line.strip()
        if not stripped:
            continue
        check_parsed = parse_check_output_line(stripped)
        if check_parsed is not None:
            commit_id, title, status = check_parsed
            if status == "N":
                skipped_not_merged += 1
                continue
            entries.append((commit_id, title))
        else:
            commit_hash, rest = parse_oneline_line(stripped)
            entries.append((commit_hash or "", rest))
    return entries, skipped_not_merged
