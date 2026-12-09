# -*- coding: utf-8 -*-
"""PatchService: check, cherry-pick, and sync-meta with batched git optimizations."""

import bisect
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from backport_agent.core.errors import DependencyError, ValidationError
from backport_agent.infra.git_client import GitClient
from backport_agent.services.patch.parsers import (
    is_valid_commit_hash,
    normalize_check_repos,
    parse_check_input_entries,
    parse_cherry_pick_entries,
    parse_describe_order,
)
from backport_agent.services.patch.rewriters import RewriterFactory

LOG = logging.getLogger(__name__)


def _find_hash_matches(
    index: Dict[str, Any], src_hash: str
) -> List[Tuple[str, str, str]]:
    full_hashes: List[str] = index["full_hashes"]
    hash_entries: List[Tuple[str, str, str]] = index["hash_entries"]
    pos = bisect.bisect_left(full_hashes, src_hash)
    matches: List[Tuple[str, str, str]] = []
    while pos < len(full_hashes) and full_hashes[pos].startswith(src_hash):
        matches.append(hash_entries[pos])
        pos += 1
    return matches


def _entry_matches_repo(
    entry: Dict[str, Optional[str]],
    index: Dict[str, Any],
    long_hash: bool,
) -> List[Dict[str, Any]]:
    title = entry.get("title") or ""
    src_hash = entry.get("hash")
    method = ""
    matches: List[Tuple[str, str, str]] = []
    if title and title in index["title_index"]:
        method = "title"
        matches = list(index["title_index"][title])
    elif src_hash:
        method = "hash"
        matches = _find_hash_matches(index, src_hash)

    result: List[Dict[str, Any]] = []
    for full_h, short_h, matched_title in matches:
        result.append(
            {
                "repo": index["name"],
                "repo_path": index["path"],
                "branch": index["branch"] or "",
                "commit_id": full_h if long_hash else short_h,
                "full_hash": full_h,
                "matched_title": matched_title,
                "match_method": method,
            }
        )
    return result


def sort_check_rows(raw: List[Tuple[int, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Sort check rows by git describe tag order + commit distance."""

    def _sort_key(pair: Tuple[int, Dict[str, Any]]) -> Tuple[int, Any, int, int, str]:
        ts, row = pair
        if row["status"] != "Y":
            return (2, (), 0, ts, row["title"])
        parsed = parse_describe_order(row["git_describe"])
        if parsed:
            return (0, parsed[0], parsed[1], ts, row["title"])
        return (1, (), 0, ts, row["title"])

    raw.sort(key=_sort_key)
    return [row for _, row in raw]


class PatchService:
    """Domain service for git patch inspection, cherry-picking, and metadata sync."""

    def __init__(
        self,
        git: Optional[GitClient] = None,
        rewriter_factory: Optional[RewriterFactory] = None,
    ) -> None:
        self.git = git or GitClient()
        self.rewriter_factory = rewriter_factory or RewriterFactory(self.git)

    def get_branch_log_oneline(
        self,
        cwd: Optional[str] = None,
        long_hash: bool = False,
        branch: Optional[str] = None,
    ) -> Optional[List[str]]:
        log_args = ["log", "--no-merges"]
        if branch:
            log_args.append(branch)
        log_args.append("--format=%H %s" if long_hash else "--oneline")
        code, out, _ = self.git.run(log_args, cwd=cwd)
        if code != 0:
            return None
        return [line for line in out.splitlines() if line.strip()]

    def _load_repo_check_index(
        self, repo_spec: Dict[str, Optional[str]]
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, str]]]:
        repo_name = repo_spec["name"] or ""
        repo_path = repo_spec["path"] or "."
        branch = repo_spec.get("branch")
        log_args = ["log", "--no-merges"]
        if branch:
            log_args.append(branch)
        log_args.append("--format=%H%x01%h%x01%s")

        code, log_out, err = self.git.run(log_args, cwd=repo_path)
        if code != 0:
            return None, {
                "repo": repo_name,
                "path": repo_path,
                "branch": branch or "",
                "error": err or "无法获取 git log，请确保在 git 仓库中且分支/引用有效",
            }

        title_index: Dict[str, List[Tuple[str, str, str]]] = {}
        hash_entries: List[Tuple[str, str, str]] = []
        for ln in log_out.splitlines():
            parts = ln.split("\x01", 2)
            if len(parts) != 3:
                continue
            full_h, short_h, title = (
                parts[0].strip(),
                parts[1].strip(),
                parts[2].strip(),
            )
            if not title:
                continue
            candidate = (full_h, short_h, title)
            title_index.setdefault(title, []).append(candidate)
            hash_entries.append(candidate)

        hash_entries.sort(key=lambda item: item[0])
        full_hashes = [item[0] for item in hash_entries]
        return (
            {
                "name": repo_name,
                "path": repo_path,
                "branch": branch,
                "title_index": title_index,
                "hash_entries": hash_entries,
                "full_hashes": full_hashes,
            },
            None,
        )

    def check_commits(
        self,
        input_lines: Sequence[str],
        *,
        repo: str = ".",
        branch: Optional[str] = None,
        long_hash: bool = False,
        repos: Optional[Sequence[Dict[str, Any]]] = None,
        sort_results: bool = True,
    ) -> Dict[str, Any]:
        """Check whether commits are merged into target branch(es)."""
        try:
            repo_specs = normalize_check_repos(repo, branch, repos)
        except ValueError as exc:
            return {
                "error": str(exc),
                "total": 0,
                "matched": 0,
                "unmatched": 0,
                "results": [],
            }

        multi_repo = repos is not None
        repo_names = {r["name"] or "" for r in repo_specs} if multi_repo else set()
        input_entries = parse_check_input_entries(input_lines, repo_names)

        indexes: List[Dict[str, Any]] = []
        repo_errors: List[Dict[str, str]] = []
        for repo_spec in repo_specs:
            index, error = self._load_repo_check_index(repo_spec)
            if error:
                repo_errors.append(error)
                continue
            if index:
                indexes.append(index)

        if not indexes and repo_errors:
            result: Dict[str, Any] = {
                "error": "无法获取任何 git log，请确保仓库路径和分支/引用有效",
                "total": 0,
                "matched": 0,
                "unmatched": 0,
                "results": [],
            }
            if multi_repo:
                result["repo_errors"] = repo_errors
            return result

        per_entry: List[Optional[Dict[str, Any]]] = []
        per_entry_alternates: List[List[Dict[str, Any]]] = []
        matched_by_repo: Dict[str, List[str]] = {}
        repo_path_by_name: Dict[str, str] = {idx["name"]: idx["path"] for idx in indexes}
        n_title_match = 0
        n_hash_match = 0

        for entry in input_entries:
            requested_repo = entry.get("repo")
            candidates: List[Dict[str, Any]] = []
            for index in indexes:
                if requested_repo and index["name"] != requested_repo:
                    continue
                candidates.extend(_entry_matches_repo(entry, index, long_hash))

            selected = candidates[0] if candidates else None
            per_entry.append(selected)
            per_entry_alternates.append(candidates[1:] if len(candidates) > 1 else [])
            if selected:
                matched_by_repo.setdefault(selected["repo"], []).append(
                    selected["full_hash"]
                )
                if selected["match_method"] == "title":
                    n_title_match += 1
                else:
                    n_hash_match += 1

        info_by_repo: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for repo_name, full_hashes in matched_by_repo.items():
            unique_hashes = list(dict.fromkeys(full_hashes))
            info_by_repo[repo_name] = self.git.get_batch_commit_info(
                unique_hashes, cwd=repo_path_by_name[repo_name]
            )

        raw: List[Tuple[int, Dict[str, Any]]] = []
        n_matched = 0
        for idx_i, entry in enumerate(input_entries):
            matched = per_entry[idx_i]
            src_hash = entry.get("hash") or ""
            title = entry.get("title") or ""
            display = title if title else (matched["matched_title"] if matched else src_hash)
            if matched:
                display = display or matched["matched_title"]
                n_matched += 1
                ci = info_by_repo.get(matched["repo"], {}).get(matched["full_hash"], {})
                ts = ci.get("timestamp", 0)
                row: Dict[str, Any] = {
                    "title": display,
                    "commit_id": matched["commit_id"],
                    "status": "Y",
                    "git_describe": ci.get("describe", ""),
                    "commit_time": ci.get("commit_time", ""),
                    "lines_changed": ci.get("lines_changed"),
                    "match_method": matched["match_method"],
                }
                if multi_repo:
                    row.update(
                        {
                            "repo": matched["repo"],
                            "repo_path": matched["repo_path"],
                            "branch": matched["branch"],
                            "alternate_matches": per_entry_alternates[idx_i],
                        }
                    )
                raw.append((ts, row))
            else:
                row = {
                    "title": display,
                    "commit_id": "",
                    "status": "N",
                    "git_describe": "",
                    "commit_time": "",
                    "lines_changed": None,
                    "match_method": "",
                }
                if multi_repo:
                    row.update(
                        {
                            "repo": entry.get("repo") or "",
                            "repo_path": "",
                            "branch": "",
                            "alternate_matches": [],
                        }
                    )
                raw.append((9999999999, row))

        output: Dict[str, Any] = {
            "total": len(input_entries),
            "matched": n_matched,
            "unmatched": len(input_entries) - n_matched,
            "results": sort_check_rows(raw) if sort_results else [r for _, r in raw],
        }
        if n_title_match or n_hash_match:
            output["title_matched"] = n_title_match
            output["hash_matched"] = n_hash_match
        if multi_repo:
            output["repo_errors"] = repo_errors
        return output

    def cherry_pick_commits(
        self,
        input_lines: Sequence[str],
        *,
        repo: str = ".",
        signoff: bool = True,
        start: int = 1,
        non_interactive: bool = True,
        log_file: Optional[Path] = None,
        conflict_prompt: Optional[Callable[[str, str, int, int], bool]] = None,
    ) -> Dict[str, Any]:
        """Batch cherry-pick commits in non-interactive (auto-abort) or interactive mode."""
        entries, skipped_not_merged = parse_cherry_pick_entries(input_lines)
        total = sum(1 for h, _ in entries if is_valid_commit_hash(h))
        start = max(1, start)
        signoff_args: List[str] = ["--signoff"] if signoff else []

        if log_file is not None:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text("", encoding="utf-8")

        def _write_log(status: str, hash_val: str, rest: str) -> None:
            if log_file is not None:
                with log_file.open("a", encoding="utf-8") as handle:
                    handle.write(f"{status}|{hash_val}|{rest}\n")

        results: List[Dict[str, str]] = []
        processed = 0
        succeeded = 0
        skipped_invalid = 0
        conflict: Optional[Dict[str, str]] = None

        for h, rest in entries:
            if not is_valid_commit_hash(h):
                skipped_invalid += 1
                results.append({"hash": h, "title": rest, "status": "SKIP"})
                _write_log("SKIP", h, rest)
                continue

            processed += 1
            if processed < start:
                results.append({"hash": h, "title": rest, "status": "SKIP"})
                continue

            code, stdout, stderr = self.git.run(
                ["cherry-pick"] + signoff_args + [h],
                cwd=repo,
                capture=non_interactive,
            )
            if code == 0:
                succeeded += 1
                results.append({"hash": h, "title": rest, "status": "OK"})
                _write_log("OK", h, rest)
                continue

            if non_interactive:
                self.git.run(["cherry-pick", "--abort"], cwd=repo)
                conflict = {"hash": h, "title": rest, "message": stderr or stdout}
                results.append({"hash": h, "title": rest, "status": "CONFLICT"})
                _write_log("CONFLICT", h, rest)
                break

            # Interactive mode: allow caller/user to resolve and continue
            should_continue = False
            if conflict_prompt is not None:
                should_continue = conflict_prompt(h, rest, processed, total)
            if not should_continue:
                conflict = {"hash": h, "title": rest, "message": stderr or stdout}
                results.append({"hash": h, "title": rest, "status": "FAIL"})
                _write_log("FAIL", h, rest)
                break

            code2, stdout2, stderr2 = self.git.run(
                ["cherry-pick", "--continue"], cwd=repo
            )
            if code2 == 0:
                succeeded += 1
                results.append({"hash": h, "title": rest, "status": "OK"})
                _write_log("OK", h, rest)
            else:
                conflict = {
                    "hash": h,
                    "title": rest,
                    "message": stderr2 or stdout2 or "cherry-pick --continue failed",
                }
                results.append({"hash": h, "title": rest, "status": "FAIL"})
                _write_log("FAIL", h, rest)
                break

        return {
            "total_valid": total,
            "processed": processed,
            "succeeded": succeeded,
            "skipped_invalid": skipped_invalid,
            "skipped_not_merged": skipped_not_merged,
            "conflict": conflict,
            "results": results,
        }

    def sync_meta_commits(
        self,
        source_branch: str,
        commit_range: str,
        *,
        repo: str = ".",
        dry_run: bool = True,
        backend: str = "auto",
        capture_rewrite: bool = True,
    ) -> Dict[str, Any]:
        """Synchronize author metadata from source_branch to commit_range.

        Eliminates N+1 `git log -1` subprocess calls by batch-fetching current
        author metadata in a single `git log --no-walk` invocation.
        """
        code, out, err = self.git.run(
            [
                "log",
                "--no-merges",
                "--format=%H%x01%s%x01%an%x01%ae%x01%ad",
                source_branch,
            ],
            cwd=repo,
        )
        if code != 0:
            return {
                "error": f"无法获取参考分支 {source_branch} 的 log: {err}",
                "total_in_range": 0,
                "matched": 0,
                "skipped_not_found": 0,
                "skipped_ambiguous": 0,
                "changes": [],
                "applied": False,
                "backend": None,
            }

        title_to_src: Dict[str, List[Dict[str, str]]] = {}
        for ln in out.splitlines():
            if not ln.strip():
                continue
            parts = ln.split("\x01")
            if len(parts) != 5:
                continue
            sh, title, an, ae, ad = parts
            title = title.strip()
            if not title:
                continue
            title_to_src.setdefault(title, []).append(
                {"hash": sh, "an": an, "ae": ae, "ad": ad}
            )

        code, out, err = self.git.run(
            ["log", "--no-merges", "--format=%H%x01%s", commit_range],
            cwd=repo,
        )
        if code != 0:
            return {
                "error": f"无法获取提交范围 {commit_range} 的 log: {err}",
                "total_in_range": 0,
                "matched": 0,
                "skipped_not_found": 0,
                "skipped_ambiguous": 0,
                "changes": [],
                "applied": False,
                "backend": None,
            }

        commits_in_range: List[Tuple[str, str]] = []
        for ln in out.splitlines():
            if not ln.strip() or "\x01" not in ln:
                continue
            h, title = ln.split("\x01", 1)
            commits_in_range.append((h.strip(), title.strip()))

        matched_pairs: List[Tuple[str, str, Dict[str, str]]] = []
        skipped_nf = 0
        skipped_amb = 0
        skipped_details: List[Dict[str, Any]] = []

        for h, title in commits_in_range:
            src_list = title_to_src.get(title)
            if not src_list:
                skipped_nf += 1
                skipped_details.append(
                    {"hash": h, "title": title, "reason": "not_found", "candidates": []}
                )
                continue
            if len(src_list) > 1:
                skipped_amb += 1
                skipped_details.append(
                    {
                        "hash": h,
                        "title": title,
                        "reason": "ambiguous",
                        "candidates": [s["hash"] for s in src_list],
                    }
                )
                continue
            matched_pairs.append((h, title, src_list[0]))

        # Single batched git query for current author metadata (eliminates N+1 forks)
        current_meta_map = self.git.get_batch_author_meta(
            [h for h, _, _ in matched_pairs], cwd=repo
        )

        changes: List[Dict[str, str]] = []
        commit_to_meta: Dict[str, Dict[str, str]] = {}
        for h, title, src in matched_pairs:
            old_an, old_ae, old_ad = current_meta_map.get(h, ("", "", ""))
            changes.append(
                {
                    "hash": h,
                    "source_hash": src["hash"],
                    "title": title,
                    "old_author": f"{old_an} <{old_ae}>",
                    "new_author": f"{src['an']} <{src['ae']}>",
                    "old_date": old_ad,
                    "new_date": src["ad"],
                }
            )
            commit_to_meta[h] = src

        applied = False
        error: Optional[str] = None
        resolved_backend: Optional[str] = None
        if commit_to_meta and not dry_run:
            try:
                rewriter = self.rewriter_factory.create(backend, cwd=repo)
                resolved_backend = rewriter.name
            except (DependencyError, ValidationError, RuntimeError) as exc:
                error = str(exc)
            else:
                rc, serr = rewriter.apply(
                    commit_to_meta, commit_range, repo, capture=capture_rewrite
                )
                if rc != 0:
                    error = f"git {resolved_backend} 执行失败: {serr}"
                else:
                    applied = True

        result: Dict[str, Any] = {
            "total_in_range": len(commits_in_range),
            "matched": len(changes),
            "skipped_not_found": skipped_nf,
            "skipped_ambiguous": skipped_amb,
            "changes": changes,
            "skipped": skipped_details,
            "applied": applied,
            "backend": resolved_backend,
        }
        if error:
            result["error"] = error
        return result
