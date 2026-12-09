# -*- coding: utf-8 -*-
"""Unified Git subprocess client with batched plumbing optimizations."""

import bisect
import subprocess
from typing import Any, Dict, List, Optional, Sequence, Tuple

_COMMIT_MARKER = "__BP_COMMIT__"
_BATCH_CHUNK_SIZE = 1000


def decode_output(data: Optional[bytes], strip: bool = True) -> str:
    """Decode subprocess bytes safely using UTF-8 replacement."""
    text = (data or b"").decode("utf-8", errors="replace")
    return text.strip() if strip else text


class _HashLookup:
    """Fast O(log N) full-hash -> requested-key resolver for mixed full/short hashes."""

    def __init__(self, commit_ids: Sequence[str]) -> None:
        self._exact: Dict[str, str] = {}
        short_pairs: List[Tuple[str, str]] = []
        for cid in commit_ids:
            low = cid.lower()
            self._exact[low] = cid
            if len(low) < 40:
                short_pairs.append((low, cid))
        short_pairs.sort(key=lambda item: item[0])
        self._short_keys: List[str] = [p[0] for p in short_pairs]
        self._short_vals: List[str] = [p[1] for p in short_pairs]

    def resolve(self, full_hash: str) -> Optional[str]:
        low = full_hash.lower()
        exact = self._exact.get(low)
        if exact is not None:
            return exact
        if not self._short_keys:
            return None
        # Binary search for the largest prefix <= low, then verify prefix match.
        idx = bisect.bisect_right(self._short_keys, low) - 1
        while idx >= 0:
            prefix = self._short_keys[idx]
            if low.startswith(prefix):
                return self._short_vals[idx]
            # If the first char differs, no earlier prefix can match.
            if not low or not prefix or low[0] != prefix[0]:
                break
            idx -= 1
        return None


class GitClient:
    """Subprocess wrapper for Git operations with batched metadata queries."""

    def run(
        self,
        args: Sequence[str],
        *,
        capture: bool = True,
        check: bool = False,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        strip_output: bool = True,
    ) -> Tuple[int, str, str]:
        """Execute a git command and always return (returncode, stdout, stderr)."""
        cmd = ["git"] + list(args)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=capture,
                cwd=cwd or ".",
                check=check,
                env=env,
            )
            if capture:
                return (
                    proc.returncode,
                    decode_output(proc.stdout, strip=strip_output),
                    decode_output(proc.stderr, strip=strip_output),
                )
            return (proc.returncode, "", "")
        except FileNotFoundError:
            return (-1, "", "git not found")
        except subprocess.CalledProcessError as exc:
            return (
                exc.returncode,
                decode_output(exc.stdout, strip=strip_output),
                decode_output(exc.stderr, strip=strip_output),
            )

    def has_filter_repo(self, cwd: Optional[str] = None) -> bool:
        """Check whether git-filter-repo is installed and runnable."""
        code, _, _ = self.run(["filter-repo", "--version"], cwd=cwd)
        return code == 0

    def get_raw_author_dates(
        self, hashes: Sequence[str], cwd: Optional[str] = None
    ) -> Dict[str, str]:
        """Batch fetch raw author dates ('epoch +tz') for commit hashes."""
        if not hashes:
            return {}
        result: Dict[str, str] = {}
        for i in range(0, len(hashes), _BATCH_CHUNK_SIZE):
            chunk = list(hashes[i : i + _BATCH_CHUNK_SIZE])
            code, out, _ = self.run(
                ["log", "--no-walk", "--date=raw", "--format=%H%x01%ad"] + chunk,
                cwd=cwd,
            )
            if code != 0:
                continue
            for line in out.splitlines():
                stripped = line.strip()
                if not stripped or "\x01" not in stripped:
                    continue
                commit_h, raw_date = stripped.split("\x01", 1)
                result[commit_h.strip()] = raw_date.strip()
        return result

    def get_batch_author_meta(
        self, hashes: Sequence[str], cwd: Optional[str] = None
    ) -> Dict[str, Tuple[str, str, str]]:
        """Batch fetch (author_name, author_email, author_date) in a single git call per chunk.

        Replaces N+1 `git log -1` invocations in sync-meta.
        """
        if not hashes:
            return {}
        result: Dict[str, Tuple[str, str, str]] = {}
        for i in range(0, len(hashes), _BATCH_CHUNK_SIZE):
            chunk = list(hashes[i : i + _BATCH_CHUNK_SIZE])
            code, out, _ = self.run(
                ["log", "--no-walk", "--format=%H%x01%an%x01%ae%x01%ad"] + chunk,
                cwd=cwd,
            )
            if code != 0:
                continue
            for line in out.splitlines():
                if not line.strip():
                    continue
                parts = line.split("\x01")
                if len(parts) == 4:
                    result[parts[0].strip()] = (parts[1], parts[2], parts[3])
        return result

    def get_batch_commit_info(
        self, commit_ids: Sequence[str], cwd: Optional[str] = None
    ) -> Dict[str, Dict[str, Any]]:
        """Batch fetch describe, timestamp, commit_time, and lines_changed.

        Optimizations over legacy implementation:
        - Uses O(log N) prefix lookup instead of O(N^2) linear scan.
        - Combines timestamp/commit_time and --numstat into ONE `git log --no-walk`
          call (reducing 3 git subprocesses to 2).
        - Chunks huge commit lists to avoid OS ARG_MAX limits.
        """
        if not commit_ids:
            return {}

        unique_ids = list(dict.fromkeys(commit_ids))
        result: Dict[str, Dict[str, Any]] = {
            cid: {
                "describe": "",
                "timestamp": 0,
                "commit_time": "",
                "lines_changed": None,
            }
            for cid in unique_ids
        }
        lookup = _HashLookup(unique_ids)

        for i in range(0, len(unique_ids), _BATCH_CHUNK_SIZE):
            chunk = unique_ids[i : i + _BATCH_CHUNK_SIZE]

            # Single combined git log call for %H, %ct, %ci, and --numstat
            code, out, _ = self.run(
                [
                    "log",
                    "--no-walk=unsorted",
                    f"--format={_COMMIT_MARKER}%x01%H%x01%ct%x01%ci",
                    "--numstat",
                ]
                + chunk,
                cwd=cwd,
                strip_output=False,
            )
            if code == 0:
                current_key: Optional[str] = None
                for line in out.splitlines():
                    if not line.strip():
                        continue
                    if line.startswith(f"{_COMMIT_MARKER}\x01"):
                        parts = line.split("\x01", 3)
                        if len(parts) == 4:
                            full_h = parts[1].strip()
                            mapped = lookup.resolve(full_h)
                            current_key = mapped
                            if mapped is not None:
                                try:
                                    result[mapped]["timestamp"] = int(parts[2].strip())
                                except ValueError:
                                    result[mapped]["timestamp"] = 0
                                result[mapped]["commit_time"] = parts[3].strip()
                                result[mapped]["lines_changed"] = 0
                        else:
                            current_key = None
                        continue

                    if current_key is None:
                        continue
                    num_parts = line.split("\t", 2)
                    if len(num_parts) < 3:
                        continue
                    added, deleted = num_parts[0].strip(), num_parts[1].strip()
                    if added.isdigit() and deleted.isdigit():
                        current_val = result[current_key]["lines_changed"]
                        result[current_key]["lines_changed"] = (
                            (current_val or 0) + int(added) + int(deleted)
                        )

            code, out, _ = self.run(
                ["describe", "--tags", "--always"] + chunk,
                cwd=cwd,
            )
            if code == 0:
                lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
                for cid, describe_line in zip(chunk, lines):
                    if cid in result and describe_line:
                        result[cid]["describe"] = describe_line

        return result

    def is_git_repo(self, cwd: Optional[str] = None) -> Tuple[bool, str]:
        """Return (True, '') if cwd is inside a valid git repository."""
        code, out, err = self.run(["rev-parse", "--git-dir"], cwd=cwd)
        if code != 0 or not out.strip():
            return False, err.strip() or "目标路径不是有效的 git 仓库"
        return True, ""

    def resolve_commit(
        self, ref: str, cwd: Optional[str] = None
    ) -> Tuple[Optional[str], str]:
        """Resolve a branch/tag/commit ref to a 40-char commit hash."""
        code, out, err = self.run(
            ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=cwd,
        )
        if code != 0 or not out.strip():
            return None, err.strip() or f"无法解析提交引用: {ref}"
        return out.splitlines()[0].strip(), ""

    def merge_base_octopus(
        self,
        refs: Sequence[str],
        *,
        cwd: Optional[str] = None,
        all_bases: bool = True,
    ) -> Tuple[Optional[List[str]], str]:
        """Compute best common ancestor(s) across all supplied refs via `--octopus`.

        Returns:
            (hashes, "") on success (hashes may be empty if no common ancestor exists)
            (None, err) on fatal git error
        """
        args = ["merge-base", "--octopus"]
        if all_bases:
            args.append("--all")
        args.extend(refs)
        code, out, err = self.run(args, cwd=cwd)
        if code == 0:
            hashes = [ln.strip() for ln in out.splitlines() if ln.strip()]
            return hashes, ""
        # git merge-base exits 1 with empty stderr when histories are disjoint (no common ancestor).
        if code == 1 and not err.strip():
            return [], ""
        return None, err.strip() or "git merge-base --octopus 执行失败"

    def rev_list_count(
        self,
        rev_args: Sequence[str],
        *,
        cwd: Optional[str] = None,
        no_merges: bool = True,
    ) -> Tuple[Optional[int], str]:
        """Count commits matching rev_args via `git rev-list --count`."""
        args = ["rev-list", "--count"]
        if no_merges:
            args.append("--no-merges")
        args.extend(rev_args)
        code, out, err = self.run(args, cwd=cwd)
        if code != 0:
            return None, err.strip() or "git rev-list --count 执行失败"
        try:
            return int(out.strip()), ""
        except ValueError:
            return None, f"无法解析 git rev-list 输出: {out}"

    def rev_list_left_right_count(
        self,
        left_ref: str,
        right_ref: str,
        *,
        cwd: Optional[str] = None,
        no_merges: bool = True,
    ) -> Tuple[Optional[Tuple[int, int]], str]:
        """Count commits exclusive to left and right in one git call via `--left-right --count`."""
        args = ["rev-list", "--left-right", "--count"]
        if no_merges:
            args.append("--no-merges")
        args.append(f"{left_ref}...{right_ref}")
        code, out, err = self.run(args, cwd=cwd)
        if code != 0:
            return None, err.strip() or "git rev-list --left-right --count 执行失败"
        parts = out.strip().split()
        if len(parts) != 2:
            return None, f"无法解析 --left-right --count 输出: {out}"
        try:
            return (int(parts[0]), int(parts[1])), ""
        except ValueError:
            return None, f"无法解析 --left-right --count 数值: {out}"

