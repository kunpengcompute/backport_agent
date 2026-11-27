# -*- coding: utf-8 -*-
"""BranchService: fast multi-branch LCA (merge-base --octopus) & patch diff counts."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from backport_agent.core.errors import GitError, ValidationError
from backport_agent.core.models import (
    AncestorCommitInfo,
    BranchAncestorReport,
    BranchDiffStats,
    PairwiseBranchDiff,
)
from backport_agent.infra.git_client import GitClient

DEFAULT_BRANCH_JOBS = 4


class BranchService:
    """Domain service for computing multi-branch common ancestors and patch counts."""

    def __init__(self, git: Optional[GitClient] = None) -> None:
        self.git = git or GitClient()

    def _describe_commit(self, commit_hash: str, cwd: str) -> str:
        code, out, _ = self.git.run(
            ["describe", "--tags", "--always", commit_hash], cwd=cwd
        )
        return out.splitlines()[0].strip() if code == 0 and out.strip() else ""

    def _load_ancestor_info(
        self, commit_hash: str, *, cwd: str, long_hash: bool
    ) -> AncestorCommitInfo:
        code, out, _ = self.git.run(
            ["log", "-1", "--format=%H%x01%h%x01%s%x01%an <%ae>%x01%ci", commit_hash],
            cwd=cwd,
        )
        full_h = commit_hash
        short_h = commit_hash[:12]
        title = ""
        author = ""
        commit_time = ""
        if code == 0 and out.strip():
            parts = out.splitlines()[0].split("\x01")
            if len(parts) == 5:
                full_h, short_h, title, author, commit_time = (
                    parts[0].strip(),
                    parts[1].strip(),
                    parts[2].strip(),
                    parts[3].strip(),
                    parts[4].strip(),
                )
        describe = self._describe_commit(full_h, cwd=cwd)
        return AncestorCommitInfo(
            commit_id=full_h if long_hash else short_h,
            full_hash=full_h,
            short_hash=short_h,
            title=title,
            author=author,
            commit_time=commit_time,
            git_describe=describe,
        )

    def _compute_pairwise(
        self,
        resolved: Sequence[Tuple[str, str]],
        *,
        cwd: str,
        no_merges: bool,
        long_hash: bool,
        jobs: int,
    ) -> List[PairwiseBranchDiff]:
        pairs: List[Tuple[Tuple[str, str], Tuple[str, str]]] = []
        n = len(resolved)
        for i in range(n):
            for j in range(i + 1, n):
                pairs.append((resolved[i], resolved[j]))

        if not pairs:
            return []

        def _one_pair(
            item: Tuple[Tuple[str, str], Tuple[str, str]],
        ) -> PairwiseBranchDiff:
            (b_left, h_left), (b_right, h_right) = item
            bases, err = self.git.merge_base_octopus(
                [h_left, h_right], cwd=cwd, all_bases=False
            )
            if bases is None:
                raise GitError(err)
            if not bases:
                return PairwiseBranchDiff(
                    left_branch=b_left,
                    right_branch=b_right,
                    has_common_ancestor=False,
                )
            base_hash = bases[0]
            lr, lr_err = self.git.rev_list_left_right_count(
                h_left, h_right, cwd=cwd, no_merges=no_merges
            )
            if lr is None:
                raise GitError(lr_err)
            desc = self._describe_commit(base_hash, cwd=cwd)
            return PairwiseBranchDiff(
                left_branch=b_left,
                right_branch=b_right,
                has_common_ancestor=True,
                common_ancestor_hash=base_hash if long_hash else base_hash[:12],
                common_ancestor_describe=desc,
                left_ahead=lr[0],
                right_ahead=lr[1],
            )

        workers = max(1, min(int(jobs), len(pairs), 8))
        if workers == 1:
            return [_one_pair(pair) for pair in pairs]
        with ThreadPoolExecutor(max_workers=workers) as executor:
            return list(executor.map(_one_pair, pairs))

    def analyze_common_ancestor(
        self,
        branches: Sequence[str],
        *,
        repo: str = ".",
        include_merges: bool = False,
        long_hash: bool = False,
        pairwise: bool = False,
        jobs: int = DEFAULT_BRANCH_JOBS,
    ) -> BranchAncestorReport:
        """Find the lowest common ancestor across N branches and count divergent patches."""
        clean_branches = [b.strip() for b in branches if b and b.strip()]
        if len(clean_branches) < 2:
            raise ValidationError("至少需要提供 2 个分支或提交引用进行比较")
        if jobs < 1:
            raise ValidationError("--jobs 必须为正整数")

        repo_path = Path(repo).resolve()
        if not repo_path.exists():
            raise ValidationError(f"仓库路径不存在: {repo}")
        repo_str = str(repo_path)

        ok_repo, repo_err = self.git.is_git_repo(cwd=repo_str)
        if not ok_repo:
            raise GitError(repo_err)

        resolved: List[Tuple[str, str]] = []
        invalid_refs: List[str] = []
        for branch_name in clean_branches:
            commit_hash, _ = self.git.resolve_commit(branch_name, cwd=repo_str)
            if commit_hash is None:
                invalid_refs.append(branch_name)
            else:
                resolved.append((branch_name, commit_hash))

        if invalid_refs:
            raise ValidationError(
                f"以下分支或引用在仓库中不存在: {', '.join(invalid_refs)}"
            )

        resolved_hashes = [h for _, h in resolved]
        bases, mb_err = self.git.merge_base_octopus(
            resolved_hashes, cwd=repo_str, all_bases=True
        )
        if bases is None:
            raise GitError(mb_err)

        if not bases:
            return BranchAncestorReport(
                repo=repo_str,
                include_merges=include_merges,
                has_common_ancestor=False,
                common_ancestor=None,
                all_common_ancestors=[],
                total_divergent_patches=0,
                branches=[
                    BranchDiffStats(
                        branch=b,
                        resolved_hash=h if long_hash else h[:12],
                        ahead_patches=0,
                        unique_patches=0,
                        is_ancestor=False,
                    )
                    for b, h in resolved
                ],
                pairwise=(
                    self._compute_pairwise(
                        resolved,
                        cwd=repo_str,
                        no_merges=not include_merges,
                        long_hash=long_hash,
                        jobs=jobs,
                    )
                    if pairwise
                    else None
                ),
                error="提供的分支之间没有共同祖先（存在独立的 orphan 历史）",
            )

        primary_lca = bases[0]
        no_merges = not include_merges
        ancestor_info = self._load_ancestor_info(
            primary_lca, cwd=repo_str, long_hash=long_hash
        )

        branch_stats: List[BranchDiffStats] = []
        total_divergent = 0

        if len(resolved) == 2:
            # Fast 2-branch path: single git rev-list --left-right --count call.
            (b0, h0), (b1, h1) = resolved[0], resolved[1]
            lr, lr_err = self.git.rev_list_left_right_count(
                h0, h1, cwd=repo_str, no_merges=no_merges
            )
            if lr is None:
                raise GitError(lr_err)
            left_cnt, right_cnt = lr
            total_divergent = left_cnt + right_cnt
            branch_stats = [
                BranchDiffStats(
                    branch=b0,
                    resolved_hash=h0 if long_hash else h0[:12],
                    ahead_patches=left_cnt,
                    unique_patches=left_cnt,
                    is_ancestor=(h0 == primary_lca),
                ),
                BranchDiffStats(
                    branch=b1,
                    resolved_hash=h1 if long_hash else h1[:12],
                    ahead_patches=right_cnt,
                    unique_patches=right_cnt,
                    is_ancestor=(h1 == primary_lca),
                ),
            ]
        else:
            # N >= 3 branches: run read-only rev-list --count queries concurrently.
            def _count_one_branch(idx: int) -> Tuple[int, int]:
                _, target_h = resolved[idx]
                ahead, err_a = self.git.rev_list_count(
                    [f"{primary_lca}..{target_h}"],
                    cwd=repo_str,
                    no_merges=no_merges,
                )
                if ahead is None:
                    raise GitError(err_a)

                others = [
                    h for j, (_, h) in enumerate(resolved) if j != idx
                ]
                unique, err_u = self.git.rev_list_count(
                    [target_h, "--not", *others],
                    cwd=repo_str,
                    no_merges=no_merges,
                )
                if unique is None:
                    raise GitError(err_u)
                return (ahead, unique)

            def _count_total() -> int:
                total, err_t = self.git.rev_list_count(
                    [*resolved_hashes, "--not", primary_lca],
                    cwd=repo_str,
                    no_merges=no_merges,
                )
                if total is None:
                    raise GitError(err_t)
                return total

            workers = max(1, min(int(jobs), len(resolved) + 1, 8))
            if workers == 1:
                per_counts = [_count_one_branch(i) for i in range(len(resolved))]
                total_divergent = _count_total()
            else:
                with ThreadPoolExecutor(max_workers=workers) as executor:
                    total_future = executor.submit(_count_total)
                    per_counts = list(
                        executor.map(_count_one_branch, range(len(resolved)))
                    )
                    total_divergent = total_future.result()

            for (b_name, h_val), (ahead_cnt, unique_cnt) in zip(resolved, per_counts):
                branch_stats.append(
                    BranchDiffStats(
                        branch=b_name,
                        resolved_hash=h_val if long_hash else h_val[:12],
                        ahead_patches=ahead_cnt,
                        unique_patches=unique_cnt,
                        is_ancestor=(h_val == primary_lca),
                    )
                )

        pairwise_diffs = (
            self._compute_pairwise(
                resolved,
                cwd=repo_str,
                no_merges=no_merges,
                long_hash=long_hash,
                jobs=jobs,
            )
            if pairwise
            else None
        )

        return BranchAncestorReport(
            repo=repo_str,
            include_merges=include_merges,
            has_common_ancestor=True,
            common_ancestor=ancestor_info,
            all_common_ancestors=[b if long_hash else b[:12] for b in bases],
            total_divergent_patches=total_divergent,
            branches=branch_stats,
            pairwise=pairwise_diffs,
        )
