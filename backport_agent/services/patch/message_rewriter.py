# -*- coding: utf-8 -*-
"""Batch commit message rewriting service by Linux / openEuler source logs."""

import json
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from backport_agent.core.models import RewriteMessageItem, RewriteMessagesReport
from backport_agent.infra.git_client import GitClient
from backport_agent.infra.git_log_index import (
    FallbackGitIndexBackend,
    GitIndexBackend,
    add_log_entry,
)

VENDOR_FORMATS = ("zj", "tx", "al")
DOWNSTREAM_TITLE_PREFIX = "downstream: "
ANBZ_LINE = "ANBZ: #IJSBBS"
SIGNOFF_LINE = "Signed-off-by: Shengming Qiu <846759657@qq.com>"

EXISTING_MARKER_RE = re.compile(
    r"^(?:"
    r"\[Upstream commit\s+[0-9a-fA-F]{40}\]"
    r"|commit\s+[0-9a-fA-F]{40}\s+(?:upstream|openEuler)"
    r"|commit\s+[0-9a-fA-F]{40}\s+(?:upstream|Upstream|openEuler)\."
    r")$"
)


def read_titles(path: Path) -> List[Tuple[int, str]]:
    """Read non-empty commit titles along with 1-based line numbers."""
    titles: List[Tuple[int, str]] = []
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line_no, raw in enumerate(handle, 1):
            title = raw.rstrip("\r\n").strip()
            if title:
                titles.append((line_no, title))
    return titles


def format_hashes(hashes: Sequence[str], limit: int = 4) -> str:
    shown = list(hashes[:limit])
    if len(hashes) > limit:
        shown.append("...")
    return ",".join(shown)


def resolve_log_title(
    title: str,
    index: Dict[str, List[str]],
    log_name: str,
) -> Tuple[Optional[str], str]:
    """Resolve a commit title against a log index, handling exact Revert pairs."""
    matches = index.get(title, [])
    if not matches:
        return None, ""
    if len(matches) == 1:
        return matches[0], ""

    revert_title = f'Revert "{title}"'
    revert_matches = index.get(revert_title, [])
    if len(matches) == len(revert_matches) + 1:
        return matches[0], ""

    return (
        None,
        (
            f"source title matched multiple commits in {log_name} log: "
            f"direct_count={len(matches)} revert_count={len(revert_matches)} "
            f"candidates={format_hashes(matches)}"
        ),
    )


def find_source(
    title: str,
    linux_index: Optional[Dict[str, List[str]]],
    openeuler_index: Dict[str, List[str]],
) -> Tuple[bool, Optional[str], Optional[str], str]:
    """Match a title preferring Linux upstream log first, then openEuler log."""
    if linux_index is not None:
        linux_match, linux_error = resolve_log_title(title, linux_index, "linux")
        if linux_error:
            return False, None, None, linux_error
        if linux_match:
            return True, "upstream", linux_match, ""

    openeuler_match, openeuler_error = resolve_log_title(
        title, openeuler_index, "openEuler"
    )
    if openeuler_error:
        return False, None, None, openeuler_error
    if openeuler_match:
        return True, "openEuler", openeuler_match, ""

    if linux_index is None:
        return False, None, None, "source not found in openEuler log"
    return False, None, None, "source not found in linux/openEuler logs"


def remove_legacy_metadata(body: List[str]) -> List[str]:
    separator_idx: Optional[int] = None
    for idx, line in enumerate(body):
        if re.fullmatch(r"-{4,}", line.strip()):
            separator_idx = idx
            break

    if separator_idx is None:
        return body

    metadata = [line.strip().lower() for line in body[:separator_idx]]
    has_category = any(line.startswith("category:") for line in metadata)
    has_bugzilla = any(line.startswith("bugzilla:") for line in metadata)
    if has_category and has_bugzilla:
        return body[separator_idx + 1 :]
    return body


def strip_leading_empty(lines: List[str]) -> List[str]:
    while lines and lines[0].strip() == "":
        lines.pop(0)
    return lines


def strip_trailing_empty(lines: List[str]) -> List[str]:
    while lines and lines[-1].strip() == "":
        lines.pop()
    return lines


def collapse_empty_lines(lines: Sequence[str]) -> List[str]:
    collapsed: List[str] = []
    for line in lines:
        if line.strip() == "":
            if collapsed and collapsed[-1] != "":
                collapsed.append("")
            continue
        collapsed.append(line)
    return collapsed


def remove_existing_marker(
    body: List[str],
    *,
    anbz_line: str = ANBZ_LINE,
) -> List[str]:
    if not body:
        return body

    if anbz_line and body[0].strip() == anbz_line:
        cursor = 1
        while cursor < len(body) and body[cursor].strip() == "":
            cursor += 1
        if cursor < len(body) and EXISTING_MARKER_RE.match(body[cursor].strip()):
            body = body[cursor + 1 :]
            return strip_leading_empty(body)
        return body

    if EXISTING_MARKER_RE.match(body[0].strip()):
        body = body[1:]
        return strip_leading_empty(body)
    return body


def format_title_and_header(
    title: str,
    source_hash: str,
    source: str,
    vendor_format: str,
    *,
    downstream_prefix: str = DOWNSTREAM_TITLE_PREFIX,
    anbz_line: str = ANBZ_LINE,
) -> Tuple[str, List[str]]:
    if vendor_format not in VENDOR_FORMATS:
        raise ValueError(f"unsupported vendor format: {vendor_format}")
    if source not in ("upstream", "openEuler"):
        raise ValueError(f"unsupported source: {source}")

    if vendor_format == "zj":
        if source == "openEuler":
            if not title.startswith(downstream_prefix):
                title = downstream_prefix + title
            return title, []
        return title, [f"commit {source_hash} upstream."]

    if vendor_format == "tx":
        if source == "upstream":
            return title, [f"[Upstream commit {source_hash}]"]
        return title, [f"commit {source_hash} openEuler"]

    return title, [
        anbz_line,
        "",
        f"commit {source_hash} {source}.",
    ]


def rewrite_commit_message(
    message: str,
    source_hash: str,
    source: str,
    vendor_format: str,
    *,
    downstream_prefix: str = DOWNSTREAM_TITLE_PREFIX,
    anbz_line: str = ANBZ_LINE,
    signoff_line: str = SIGNOFF_LINE,
) -> str:
    """Rewrite a single commit message according to the vendor format rules."""
    normalized = message.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    strip_trailing_empty(lines)
    if not lines:
        return normalized if normalized.endswith("\n") else normalized + "\n"

    title = lines[0].rstrip()
    body = lines[1:]
    body = remove_legacy_metadata(body)
    body = strip_leading_empty(body)
    body = remove_existing_marker(body, anbz_line=anbz_line)
    body = strip_trailing_empty(body)

    title, header = format_title_and_header(
        title,
        source_hash,
        source,
        vendor_format,
        downstream_prefix=downstream_prefix,
        anbz_line=anbz_line,
    )
    output = [title, ""]
    if header:
        output.extend(header)
        output.append("")
    if body:
        output.extend(body)
        if signoff_line and body[-1] != signoff_line:
            output.append(signoff_line)
    elif signoff_line:
        output.append(signoff_line)
    output = collapse_empty_lines(output)
    output = strip_trailing_empty(output)
    return "\n".join(output) + "\n"


def short_error(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return "unknown error"
    return " | ".join(lines[-8:])


def run_msg_filter_stdin(mapping_file: str) -> int:
    """Read raw commit message from stdin and emit rewritten message to stdout."""
    with open(mapping_file, "r", encoding="utf-8") as handle:
        mapping = json.load(handle)

    commit_hash = os.environ.get("GIT_COMMIT", "").lower()
    message_bytes = sys.stdin.buffer.read()
    entry = mapping.get(commit_hash)
    if not entry:
        sys.stdout.buffer.write(message_bytes)
        return 0

    message = message_bytes.decode("utf-8", errors="surrogateescape")
    rewritten = rewrite_commit_message(
        message,
        entry["source_hash"],
        entry["source"],
        entry["vendor_format"],
        downstream_prefix=entry.get("downstream_prefix", DOWNSTREAM_TITLE_PREFIX),
        anbz_line=entry.get("anbz_line", ANBZ_LINE),
        signoff_line=entry.get("signoff_line", SIGNOFF_LINE),
    )
    sys.stdout.buffer.write(rewritten.encode("utf-8", errors="surrogateescape"))
    return 0


class MessageRewriteService:
    """Service orchestrating source-log matching and git filter-branch message rewriting."""

    def __init__(
        self,
        git: Optional[GitClient] = None,
        log_index_backend: Optional[GitIndexBackend] = None,
    ) -> None:
        self.git = git or GitClient()
        self.log_index_backend = log_index_backend or FallbackGitIndexBackend()

    def ensure_git_repo(self, repo: Path) -> Optional[str]:
        code, out, err = self.git.run(
            ["rev-parse", "--is-inside-work-tree"], cwd=str(repo)
        )
        if code != 0 or out.strip() != "true":
            return err.strip() or "target path is not a git worktree"

        code, out, err = self.git.run(
            ["rev-parse", "--is-bare-repository"], cwd=str(repo)
        )
        if code != 0:
            return err.strip() or "failed to inspect target repository"
        if out.strip() == "true":
            return "target repository must not be bare"
        return None

    def ensure_ready_to_rewrite(self, repo: Path) -> Optional[str]:
        code, out, err = self.git.run(["rev-parse", "--git-dir"], cwd=str(repo))
        if code != 0:
            return err.strip() or "failed to inspect git dir"

        git_dir = Path(out.strip())
        if not git_dir.is_absolute():
            git_dir = repo / git_dir

        blockers = [
            ("rebase is in progress", git_dir / "rebase-merge"),
            ("rebase or am is in progress", git_dir / "rebase-apply"),
            ("merge is in progress", git_dir / "MERGE_HEAD"),
            ("cherry-pick is in progress", git_dir / "CHERRY_PICK_HEAD"),
            ("revert is in progress", git_dir / "REVERT_HEAD"),
        ]
        for reason, path in blockers:
            if path.exists():
                return reason

        code, _, err = self.git.run(["diff", "--quiet", "--"], cwd=str(repo))
        if code != 0:
            return f"working tree has unstaged changes: {err.strip()}"

        code, _, err = self.git.run(
            ["diff", "--cached", "--quiet", "--"], cwd=str(repo)
        )
        if code != 0:
            return f"index has staged changes: {err.strip()}"
        return None

    def get_target_index(
        self, repo: Path, commit_range: Optional[str]
    ) -> Tuple[Optional[Dict[str, List[str]]], str]:
        log_ref = commit_range if commit_range else "HEAD"
        code, out, err = self.git.run(
            ["log", "--no-merges", "--format=%H%x01%s", log_ref],
            cwd=str(repo),
            strip_output=False,
        )
        if code != 0:
            return None, err.strip() or "failed to read target git log"

        index: Dict[str, List[str]] = {}
        for raw in out.splitlines():
            if not raw.strip() or "\x01" not in raw:
                continue
            commit_hash, title = raw.split("\x01", 1)
            add_log_entry(index, commit_hash, title)
        return index, ""

    def default_rewrite_range(
        self, repo: Path, oldest_target: str
    ) -> Tuple[Optional[str], str]:
        if not oldest_target:
            return None, "missing oldest matched target commit"

        code, parent, _ = self.git.run(
            ["rev-parse", "--verify", f"{oldest_target}^"], cwd=str(repo)
        )
        if code != 0:
            return "HEAD", ""
        return f"{parent.strip()}..HEAD", ""

    def run_filter_branch(
        self,
        repo: Path,
        rewrite_range: str,
        mapping: Dict[str, Dict[str, str]],
    ) -> Tuple[bool, str]:
        mapping_path = ""
        helper_path = ""
        package_root = str(Path(__file__).resolve().parents[3])
        try:
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                delete=False,
                prefix="rewrite-message-map-",
                suffix=".json",
            ) as handle:
                json.dump(mapping, handle, ensure_ascii=False)
                mapping_path = handle.name

            helper_code = (
                "import sys\n"
                f"sys.path.insert(0, {package_root!r})\n"
                "from backport_agent.services.patch.message_rewriter import run_msg_filter_stdin\n"
                "sys.exit(run_msg_filter_stdin(sys.argv[1]))\n"
            )
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                delete=False,
                prefix="rewrite-message-helper-",
                suffix=".py",
            ) as handle:
                handle.write(helper_code)
                helper_path = handle.name

            filter_cmd = "{0} {1} {2}".format(
                shlex.quote(sys.executable or "python3"),
                shlex.quote(helper_path),
                shlex.quote(mapping_path),
            )
            env = os.environ.copy()
            env["FILTER_BRANCH_SQUELCH_WARNING"] = "1"
            code, _, err = self.git.run(
                ["filter-branch", "-f", "--msg-filter", filter_cmd, rewrite_range],
                cwd=str(repo),
                env=env,
            )
            if code != 0:
                return False, short_error(err)
            return True, ""
        finally:
            for path in (mapping_path, helper_path):
                if path:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass

    def rewrite_messages(
        self,
        *,
        vendor_format: str,
        titles_file: Path,
        openeuler_log: Path,
        linux_log: Optional[Path] = None,
        repo: Path = Path("."),
        commit_range: Optional[str] = None,
        dry_run: bool = False,
        downstream_prefix: str = DOWNSTREAM_TITLE_PREFIX,
        anbz_line: str = ANBZ_LINE,
        signoff_line: str = SIGNOFF_LINE,
    ) -> RewriteMessagesReport:
        if vendor_format not in VENDOR_FORMATS:
            return RewriteMessagesReport(
                total=0,
                dry_run=dry_run,
                vendor_format=vendor_format,
                error=f"unsupported vendor format: {vendor_format}",
            )

        checks: List[Tuple[str, Path]] = [
            ("titles", titles_file),
            ("openeuler log", openeuler_log),
        ]
        if linux_log is not None:
            checks.append(("linux log", linux_log))
        for label, path in checks:
            if not path.is_file():
                return RewriteMessagesReport(
                    total=0,
                    dry_run=dry_run,
                    vendor_format=vendor_format,
                    error=f"{label} file not found: {path}",
                )

        repo_resolved = repo.resolve()
        repo_error = self.ensure_git_repo(repo_resolved)
        if repo_error:
            return RewriteMessagesReport(
                total=0,
                dry_run=dry_run,
                vendor_format=vendor_format,
                error=repo_error,
            )

        if not dry_run:
            ready_error = self.ensure_ready_to_rewrite(repo_resolved)
            if ready_error:
                return RewriteMessagesReport(
                    total=0,
                    dry_run=dry_run,
                    vendor_format=vendor_format,
                    error=ready_error,
                )

        titles = read_titles(titles_file)
        if not titles:
            return RewriteMessagesReport(
                total=0,
                dry_run=dry_run,
                vendor_format=vendor_format,
                error=f"no non-empty titles found in {titles_file}",
            )

        linux_index = (
            self.log_index_backend.parse_git_log(linux_log)
            if linux_log is not None
            else None
        )
        openeuler_index = self.log_index_backend.parse_git_log(openeuler_log)

        target_index, target_error = self.get_target_index(repo_resolved, commit_range)
        if target_index is None:
            return RewriteMessagesReport(
                total=len(titles),
                dry_run=dry_run,
                vendor_format=vendor_format,
                error=target_error,
            )

        items: List[RewriteMessageItem] = []
        work_items: List[Dict[str, str]] = []
        mapping: Dict[str, Dict[str, str]] = {}
        fail_count = 0

        for line_no, title in titles:
            ok, source, source_hash, reason = find_source(
                title, linux_index, openeuler_index
            )
            if not ok:
                items.append(
                    RewriteMessageItem(
                        status="FAIL", line_no=line_no, title=title, reason=reason
                    )
                )
                fail_count += 1
                continue

            target_matches = target_index.get(title, [])
            if len(target_matches) > 1:
                items.append(
                    RewriteMessageItem(
                        status="FAIL",
                        line_no=line_no,
                        title=title,
                        reason=f"target title matched multiple commits: {format_hashes(target_matches)}",
                    )
                )
                fail_count += 1
                continue
            if len(target_matches) == 0:
                items.append(
                    RewriteMessageItem(
                        status="FAIL",
                        line_no=line_no,
                        title=title,
                        reason="target title not found",
                    )
                )
                fail_count += 1
                continue

            target_hash = target_matches[0]
            work_items.append(
                {
                    "line_no": str(line_no),
                    "title": title,
                    "target_hash": target_hash,
                    "source": source or "",
                    "source_hash": source_hash or "",
                }
            )
            mapping[target_hash] = {
                "source": source or "",
                "source_hash": source_hash or "",
                "vendor_format": vendor_format,
                "downstream_prefix": downstream_prefix,
                "anbz_line": anbz_line,
                "signoff_line": signoff_line,
            }

        if dry_run:
            for w in work_items:
                items.append(
                    RewriteMessageItem(
                        status="WOULD",
                        line_no=int(w["line_no"]),
                        title=w["title"],
                        target_hash=w["target_hash"],
                        source=w["source"],
                        source_hash=w["source_hash"],
                    )
                )
            return RewriteMessagesReport(
                total=len(titles),
                would=len(work_items),
                failed=fail_count,
                dry_run=True,
                vendor_format=vendor_format,
                rewrite_range=commit_range or "",
                applied=False,
                items=items,
            )

        if not work_items:
            return RewriteMessagesReport(
                total=len(titles),
                failed=fail_count,
                dry_run=False,
                vendor_format=vendor_format,
                rewrite_range=commit_range or "",
                applied=False,
                items=items,
            )

        if commit_range:
            rewrite_range = commit_range
        else:
            computed_range, range_error = self.default_rewrite_range(
                repo_resolved, work_items[0]["target_hash"]
            )
            if range_error or not computed_range:
                reason = f"failed to compute default rewrite range: {range_error or 'unknown error'}"
                for w in work_items:
                    items.append(
                        RewriteMessageItem(
                            status="FAIL",
                            line_no=int(w["line_no"]),
                            title=w["title"],
                            reason=reason,
                            target_hash=w["target_hash"],
                            source=w["source"],
                            source_hash=w["source_hash"],
                        )
                    )
                return RewriteMessagesReport(
                    total=len(titles),
                    failed=fail_count + len(work_items),
                    dry_run=False,
                    vendor_format=vendor_format,
                    applied=False,
                    items=items,
                    error=reason,
                )
            rewrite_range = computed_range

        ok, error = self.run_filter_branch(repo_resolved, rewrite_range, mapping)
        if not ok:
            reason = f"git filter-branch failed: {error}"
            for w in work_items:
                items.append(
                    RewriteMessageItem(
                        status="FAIL",
                        line_no=int(w["line_no"]),
                        title=w["title"],
                        reason=reason,
                        target_hash=w["target_hash"],
                        source=w["source"],
                        source_hash=w["source_hash"],
                    )
                )
            return RewriteMessagesReport(
                total=len(titles),
                failed=fail_count + len(work_items),
                dry_run=False,
                vendor_format=vendor_format,
                rewrite_range=rewrite_range,
                applied=False,
                items=items,
                error=reason,
            )

        for w in work_items:
            items.append(
                RewriteMessageItem(
                    status="SUCCESS",
                    line_no=int(w["line_no"]),
                    title=w["title"],
                    target_hash=w["target_hash"],
                    source=w["source"],
                    source_hash=w["source_hash"],
                )
            )
        return RewriteMessagesReport(
            total=len(titles),
            success=len(work_items),
            failed=fail_count,
            dry_run=False,
            vendor_format=vendor_format,
            rewrite_range=rewrite_range,
            applied=True,
            items=items,
        )
