# -*- coding: utf-8 -*-
"""Domain data models with JSON-friendly serialization."""

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class CheckResultRow:
    """Single commit check result row."""

    title: str
    commit_id: str
    status: str
    git_describe: str = ""
    commit_time: str = ""
    lines_changed: Optional[int] = None
    match_method: str = ""
    repo: Optional[str] = None
    repo_path: Optional[str] = None
    branch: Optional[str] = None
    alternate_matches: Optional[List[Dict[str, Any]]] = None

    def to_dict(self, multi_repo: bool = False) -> Dict[str, Any]:
        row: Dict[str, Any] = {
            "title": self.title,
            "commit_id": self.commit_id,
            "status": self.status,
            "git_describe": self.git_describe,
            "commit_time": self.commit_time,
            "lines_changed": self.lines_changed,
            "match_method": self.match_method,
        }
        if multi_repo:
            row["repo"] = self.repo or ""
            row["repo_path"] = self.repo_path or ""
            row["branch"] = self.branch or ""
            row["alternate_matches"] = (
                list(self.alternate_matches) if self.alternate_matches is not None else []
            )
        return row


@dataclass
class PRStatsItem:
    """Statistics collected for a single PR URL."""

    url: str
    platform: str
    commit_count: int
    lines_changed: int
    commits: str = ""
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FileCheckReport:
    """Structured output for batch basename file presence checks."""

    total: int
    found: int
    not_found: int
    roots: List[str]
    warnings: List[str]
    results: List[Dict[str, str]]
    scanner: str = "python"
    csv_file: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "total": self.total,
            "found": self.found,
            "not_found": self.not_found,
            "scanner": self.scanner,
            "roots": list(self.roots),
            "warnings": list(self.warnings),
            "results": list(self.results),
        }
        if self.csv_file:
            data["csv_file"] = self.csv_file
        return data


@dataclass
class RewriteMessageItem:
    """Single item result for rewrite-messages."""

    status: str
    line_no: int
    title: str
    reason: str = ""
    target_hash: str = ""
    source: str = ""
    source_hash: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "status": self.status,
            "line_no": self.line_no,
            "title": self.title,
        }
        if self.reason:
            data["reason"] = self.reason
        if self.target_hash:
            data["target_hash"] = self.target_hash
        if self.source:
            data["source"] = self.source
        if self.source_hash:
            data["source_hash"] = self.source_hash
        return data


@dataclass
class RewriteMessagesReport:
    """Summary report for batch commit message rewriting."""

    total: int
    would: int = 0
    success: int = 0
    failed: int = 0
    dry_run: bool = False
    vendor_format: str = ""
    rewrite_range: str = ""
    applied: bool = False
    items: List[RewriteMessageItem] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "total": self.total,
            "would": self.would,
            "success": self.success,
            "failed": self.failed,
            "dry_run": self.dry_run,
            "vendor_format": self.vendor_format,
            "rewrite_range": self.rewrite_range,
            "applied": self.applied,
            "items": [item.to_dict() for item in self.items],
        }
        if self.error:
            data["error"] = self.error
        return data
