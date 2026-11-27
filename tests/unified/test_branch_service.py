# -*- coding: utf-8 -*-
"""Isolated Git repository tests for BranchService and `branch` CLI commands."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from backport_agent.core.errors import GitError, ValidationError
from backport_agent.services.branch.service import BranchService

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_NAME", "Tester")
    env.setdefault("GIT_AUTHOR_EMAIL", "tester@example.com")
    env.setdefault("GIT_COMMITTER_NAME", "Tester")
    env.setdefault("GIT_COMMITTER_EMAIL", "tester@example.com")
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        check=True,
    )
    return proc.stdout.strip()


def _commit_file(repo: Path, filename: str, content: str, msg: str) -> str:
    (repo / filename).write_text(content, encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "backport.py"), *args],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )


class TestBranchServiceAndCLI(unittest.TestCase):
    def test_two_branches_with_merge_commit_no_merges_vs_include_merges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")
            base = _commit_file(repo, "base.txt", "v0\n", "base: initial commit")
            _git(repo, "tag", "v6.6")

            # Branch A: 2 commits + a non-ff merge commit (1 side commit merged in)
            _git(repo, "checkout", "-b", "branch-a", "main")
            _commit_file(repo, "a1.txt", "a1\n", "a: patch 1")
            _git(repo, "checkout", "-b", "side-a", "branch-a")
            _commit_file(repo, "side.txt", "side\n", "a: side patch")
            _git(repo, "checkout", "branch-a")
            _commit_file(repo, "a2.txt", "a2\n", "a: patch 2")
            _git(repo, "merge", "--no-ff", "side-a", "-m", "Merge side-a into branch-a")
            # Now branch-a has 3 non-merge commits (a1, side, a2) and 4 total commits ahead of base

            # Branch B: 2 non-merge commits ahead of base
            _git(repo, "checkout", "-b", "branch-b", "main")
            _commit_file(repo, "b1.txt", "b1\n", "b: patch 1")
            _commit_file(repo, "b2.txt", "b2\n", "b: patch 2")

            svc = BranchService()
            rep_default = svc.analyze_common_ancestor(
                ["branch-a", "branch-b"], repo=str(repo), long_hash=True
            )
            self.assertTrue(rep_default.has_common_ancestor)
            self.assertIsNotNone(rep_default.common_ancestor)
            self.assertEqual(rep_default.common_ancestor.full_hash, base)
            self.assertEqual(rep_default.common_ancestor.commit_id, base)
            self.assertEqual(rep_default.common_ancestor.git_describe, "v6.6")
            self.assertEqual(rep_default.total_divergent_patches, 5)
            self.assertEqual(rep_default.branches[0].ahead_patches, 3)
            self.assertEqual(rep_default.branches[0].unique_patches, 3)
            self.assertEqual(rep_default.branches[1].ahead_patches, 2)
            self.assertEqual(rep_default.branches[1].unique_patches, 2)

            rep_merges = svc.analyze_common_ancestor(
                ["branch-a", "branch-b"], repo=str(repo), include_merges=True
            )
            self.assertEqual(rep_merges.branches[0].ahead_patches, 4)
            self.assertEqual(rep_merges.branches[1].ahead_patches, 2)
            self.assertEqual(rep_merges.total_divergent_patches, 6)

    def test_three_branches_octopus_lca_unique_and_pairwise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "base-branch")
            base = _commit_file(repo, "root.txt", "root\n", "root: base commit")
            _git(repo, "tag", "v1.0")

            # B1: 2 commits directly off base
            _git(repo, "checkout", "-b", "b1", "base-branch")
            _commit_file(repo, "b1_1.txt", "1\n", "b1: patch 1")
            _commit_file(repo, "b1_2.txt", "2\n", "b1: patch 2")

            # Shared trunk off base: 2 commits
            _git(repo, "checkout", "-b", "shared", "base-branch")
            _commit_file(repo, "s1.txt", "1\n", "shared: patch 1")
            shared_tip = _commit_file(repo, "s2.txt", "2\n", "shared: patch 2")
            _git(repo, "tag", "v1.1-shared")

            # B2: 1 commit off shared
            _git(repo, "checkout", "-b", "b2", "shared")
            _commit_file(repo, "b2_1.txt", "1\n", "b2: patch 1")

            # B3: 3 commits off shared
            _git(repo, "checkout", "-b", "b3", "shared")
            _commit_file(repo, "b3_1.txt", "1\n", "b3: patch 1")
            _commit_file(repo, "b3_2.txt", "2\n", "b3: patch 2")
            _commit_file(repo, "b3_3.txt", "3\n", "b3: patch 3")

            svc = BranchService()
            report = svc.analyze_common_ancestor(
                ["b1", "b2", "b3"], repo=str(repo), pairwise=True, long_hash=True
            )
            # Global octopus LCA MUST be `base` (not `shared_tip`)
            self.assertTrue(report.has_common_ancestor)
            self.assertEqual(report.common_ancestor.full_hash, base)
            # Total unique divergent patches = 2 (b1) + 2 (shared) + 1 (b2) + 3 (b3) = 8
            self.assertEqual(report.total_divergent_patches, 8)

            by_name = {b.branch: b for b in report.branches}
            self.assertEqual(by_name["b1"].ahead_patches, 2)
            self.assertEqual(by_name["b1"].unique_patches, 2)
            self.assertEqual(by_name["b2"].ahead_patches, 3)  # 2 shared + 1 unique
            self.assertEqual(by_name["b2"].unique_patches, 1)
            self.assertEqual(by_name["b3"].ahead_patches, 5)  # 2 shared + 3 unique
            self.assertEqual(by_name["b3"].unique_patches, 3)

            # Pairwise: (b2, b3) must find local LCA = shared_tip with left=1, right=3
            self.assertIsNotNone(report.pairwise)
            self.assertEqual(len(report.pairwise), 3)
            pair_b2_b3 = [
                p
                for p in report.pairwise
                if p.left_branch == "b2" and p.right_branch == "b3"
            ][0]
            self.assertTrue(pair_b2_b3.has_common_ancestor)
            self.assertEqual(pair_b2_b3.common_ancestor_hash, shared_tip)
            self.assertEqual(pair_b2_b3.common_ancestor_describe, "v1.1-shared")
            self.assertEqual(pair_b2_b3.left_ahead, 1)
            self.assertEqual(pair_b2_b3.right_ahead, 3)

            # Also test CLI text & JSON output via aliases `lca` and `merge-base`
            proc_json = _run_cli(
                "-v",
                "--format",
                "json",
                "branch",
                "lca",
                "b1",
                "b2",
                "b3",
                "-C",
                str(repo),
                "--pairwise",
            )
            self.assertEqual(proc_json.returncode, 0, msg=proc_json.stderr)
            payload = json.loads(proc_json.stdout)
            self.assertEqual(payload["total_divergent_patches"], 8)
            self.assertEqual(len(payload["pairwise"]), 3)

            proc_text = _run_cli(
                "branch", "merge-base", "b1", "b2", "b3", "-C", str(repo), "--pairwise"
            )
            self.assertEqual(proc_text.returncode, 0, msg=proc_text.stderr)
            self.assertIn("最近公共祖先 (LCA)", proc_text.stdout)
            self.assertIn("两两分支局部公共祖先", proc_text.stdout)

    def test_ancestor_relationship_and_orphan_branch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")
            base = _commit_file(repo, "a.txt", "1\n", "init")
            _git(repo, "checkout", "-b", "child")
            _commit_file(repo, "b.txt", "2\n", "child commit")

            svc = BranchService()
            rep = svc.analyze_common_ancestor(["main", "child"], repo=str(repo))
            self.assertEqual(rep.common_ancestor.full_hash, base)
            self.assertTrue(rep.branches[0].is_ancestor)
            self.assertEqual(rep.branches[0].ahead_patches, 0)
            self.assertFalse(rep.branches[1].is_ancestor)
            self.assertEqual(rep.branches[1].ahead_patches, 1)

            # Create an orphan branch with completely unrelated history
            _git(repo, "checkout", "--orphan", "orphan-branch")
            _git(repo, "rm", "-rf", ".")
            _commit_file(repo, "orphan.txt", "o\n", "orphan root")

            orphan_rep = svc.analyze_common_ancestor(
                ["main", "orphan-branch"], repo=str(repo)
            )
            self.assertFalse(orphan_rep.has_common_ancestor)
            self.assertIsNone(orphan_rep.common_ancestor)

            proc = _run_cli(
                "branch",
                "common-ancestor",
                "main",
                "orphan-branch",
                "-C",
                str(repo),
                "--format",
                "json",
            )
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertFalse(data["has_common_ancestor"])

    def test_validation_and_error_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")
            _commit_file(repo, "a.txt", "1\n", "init")

            svc = BranchService()
            with self.assertRaises(ValidationError):
                svc.analyze_common_ancestor(["main"], repo=str(repo))
            with self.assertRaises(ValidationError):
                svc.analyze_common_ancestor(["main", "does-not-exist"], repo=str(repo))

            non_git = Path(tmp) / "not-a-repo"
            non_git.mkdir()
            with self.assertRaises(GitError):
                svc.analyze_common_ancestor(["main", "dev"], repo=str(non_git))

            proc = _run_cli(
                "branch",
                "lca",
                "main",
                "bad-ref",
                "-C",
                str(repo),
                "--format",
                "json",
            )
            self.assertEqual(proc.returncode, 2)
            err_payload = json.loads(proc.stdout)
            self.assertEqual(err_payload["exit_code"], 2)
            self.assertIn("bad-ref", err_payload["error"])


if __name__ == "__main__":
    unittest.main()
