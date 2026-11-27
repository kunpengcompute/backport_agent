# -*- coding: utf-8 -*-
"""Isolated Git repository tests for PatchService and MessageRewriteService."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backport_agent.infra.git_client import GitClient
from backport_agent.infra.git_log_index import (
    NativeGitIndexBackend,
    PythonGitIndexBackend,
)
from backport_agent.infra.native import find_native_binary
from backport_agent.services.patch.message_rewriter import (
    MessageRewriteService,
    rewrite_commit_message,
)
from backport_agent.services.patch.service import PatchService

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(repo: Path, *args: str, env: dict = None) -> str:
    merged_env = os.environ.copy()
    merged_env.setdefault("GIT_AUTHOR_NAME", "Tester")
    merged_env.setdefault("GIT_AUTHOR_EMAIL", "tester@example.com")
    merged_env.setdefault("GIT_COMMITTER_NAME", "Tester")
    merged_env.setdefault("GIT_COMMITTER_EMAIL", "tester@example.com")
    if env:
        merged_env.update(env)
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=merged_env,
        check=True,
    )
    return proc.stdout.strip()


def _init_sample_repo(repo: Path) -> dict:
    _git(repo, "init", "-b", "main")
    (repo / "a.txt").write_text("line1\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(
        repo,
        "commit",
        "-m",
        "init: base commit",
        env={
            "GIT_AUTHOR_NAME": "Base Author",
            "GIT_AUTHOR_EMAIL": "base@example.com",
            "GIT_AUTHOR_DATE": "2025-01-01T00:00:00+00:00",
        },
    )
    _git(repo, "tag", "v1.0")
    base_hash = _git(repo, "rev-parse", "HEAD")

    (repo / "a.txt").write_text("line1\nline2\nline3\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(
        repo,
        "commit",
        "-m",
        "mm: fix page leak",
        env={
            "GIT_AUTHOR_NAME": "Alice Orig",
            "GIT_AUTHOR_EMAIL": "alice@kernel.org",
            "GIT_AUTHOR_DATE": "2025-02-01T10:00:00+00:00",
        },
    )
    c1 = _git(repo, "rev-parse", "HEAD")

    (repo / "b.txt").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "b.txt")
    _git(
        repo,
        "commit",
        "-m",
        "sched: improve wakeup",
        env={
            "GIT_AUTHOR_NAME": "Bob Orig",
            "GIT_AUTHOR_EMAIL": "bob@kernel.org",
            "GIT_AUTHOR_DATE": "2025-02-02T10:00:00+00:00",
        },
    )
    c2 = _git(repo, "rev-parse", "HEAD")

    return {"base": base_hash, "c1": c1, "c2": c2}


class TestPatchServiceIsolatedGit(unittest.TestCase):
    def test_check_single_and_multi_repo_and_cli_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo1 = tmp_path / "repo1"
            repo2 = tmp_path / "repo2"
            repo1.mkdir()
            repo2.mkdir()
            hashes1 = _init_sample_repo(repo1)

            _git(repo2, "init", "-b", "main")
            (repo2 / "net.txt").write_text("net\n", encoding="utf-8")
            _git(repo2, "add", "net.txt")
            _git(repo2, "commit", "-m", "net: fix skb leak")

            svc = PatchService()
            # Test mixed title, hash+title, hash-only, and unmatched
            res = svc.check_commits(
                [
                    "sched: improve wakeup",
                    f"{hashes1['c1'][:12]} mm: fix page leak",
                    hashes1["c1"][:12],
                    "missing: nonexistent patch",
                ],
                repo=str(repo1),
                long_hash=True,
                sort_results=True,
            )
            self.assertEqual(res["total"], 4)
            self.assertEqual(res["matched"], 3)
            self.assertEqual(res["unmatched"], 1)
            # First matched should be c1 (distance 1 from v1.0) before c2 (distance 2)
            self.assertEqual(res["results"][0]["commit_id"], hashes1["c1"])
            self.assertEqual(res["results"][0]["lines_changed"], 2)
            self.assertEqual(res["results"][2]["commit_id"], hashes1["c2"])
            self.assertEqual(res["results"][2]["lines_changed"], 1)
            self.assertEqual(res["results"][3]["status"], "N")

            # Test --no-sort preserves exact input order
            unsorted = svc.check_commits(
                ["sched: improve wakeup", "mm: fix page leak"],
                repo=str(repo1),
                sort_results=False,
            )
            self.assertEqual(unsorted["results"][0]["title"], "sched: improve wakeup")
            self.assertEqual(unsorted["results"][1]["title"], "mm: fix page leak")

            # Test multi-repo with invalid repo error tolerance & --include-repo CLI
            repos_json = tmp_path / "repos.json"
            repos_json.write_text(
                json.dumps(
                    [
                        {"name": "k1", "path": str(repo1), "branch": "main"},
                        {"name": "bad", "path": str(tmp_path / "missing"), "branch": "main"},
                        {"name": "k2", "path": str(repo2)},
                    ]
                ),
                encoding="utf-8",
            )
            inp = tmp_path / "in.txt"
            out = tmp_path / "out.txt"
            inp.write_text(
                "k2\tnet: fix skb leak\nmm: fix page leak\n", encoding="utf-8"
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "backport.py"),
                    "-v",
                    "--format",
                    "json",
                    "patch",
                    "check",
                    str(inp),
                    str(out),
                    "--repos-file",
                    str(repos_json),
                    "--include-repo",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)  # stdout must be pure JSON even with -v
            self.assertEqual(payload["matched"], 2)
            self.assertEqual(len(payload["repo_errors"]), 1)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(len(lines[0].split("|")), 7)

    def test_batch_commit_info_short_hash_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            hashes = _init_sample_repo(repo)
            client = GitClient()
            info = client.get_batch_commit_info(
                [hashes["c1"][:10], hashes["c2"]], cwd=str(repo)
            )
            self.assertEqual(info[hashes["c1"][:10]]["lines_changed"], 2)
            self.assertEqual(info[hashes["c2"]]["lines_changed"], 1)
            self.assertTrue(info[hashes["c1"][:10]]["describe"].startswith("v1.0-1-g"))

    def test_cherry_pick_5_and_6_col_and_non_interactive_conflict_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "repo"
            repo.mkdir()
            hashes = _init_sample_repo(repo)

            # Create target branch at base with a conflicting change on a.txt
            _git(repo, "checkout", "-b", "target", hashes["base"])
            (repo / "a.txt").write_text("line1\nconflict_here\n", encoding="utf-8")
            _git(repo, "add", "a.txt")
            _git(repo, "commit", "-m", "downstream: modify a.txt")

            # Feed 6-col (c2 clean), 5-col status=N (skipped), and 6-col (c1 conflict)
            patch_file = tmp_path / "patches.txt"
            patch_file.write_text(
                f"sched: improve wakeup|{hashes['c2'][:12]}|Y|v1.0-2-g000|2025-02-02|1\n"
                "skipped patch||N|||\n"
                f"mm: fix page leak|{hashes['c1'][:12]}|Y|v1.0-1-g000|2025-02-01|2\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "backport.py"),
                    "patch",
                    "cherry-pick",
                    str(patch_file),
                    "-C",
                    str(repo),
                    "--non-interactive",
                    "--format",
                    "json",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 3, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["succeeded"], 1)
            self.assertEqual(payload["skipped_not_merged"], 1)
            self.assertIsNotNone(payload["conflict"])
            self.assertEqual(payload["conflict"]["hash"], hashes["c1"][:12])
            # Ensure cherry-pick was cleanly aborted (no CHERRY_PICK_HEAD left behind)
            self.assertFalse((repo / ".git" / "CHERRY_PICK_HEAD").exists())

    def test_sync_meta_dry_run_eliminates_n_plus_1_git_log_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            hashes = _init_sample_repo(repo)

            # Create backport branch with different authors for same titles
            _git(repo, "checkout", "-b", "backport", hashes["base"])
            (repo / "a.txt").write_text("line1\nline2\nline3\n", encoding="utf-8")
            _git(repo, "add", "a.txt")
            _git(
                repo,
                "commit",
                "-m",
                "mm: fix page leak",
                env={
                    "GIT_AUTHOR_NAME": "Backporter",
                    "GIT_AUTHOR_EMAIL": "bp@company.com",
                },
            )
            (repo / "b.txt").write_text("hello\n", encoding="utf-8")
            _git(repo, "add", "b.txt")
            _git(
                repo,
                "commit",
                "-m",
                "sched: improve wakeup",
                env={
                    "GIT_AUTHOR_NAME": "Backporter",
                    "GIT_AUTHOR_EMAIL": "bp@company.com",
                },
            )

            client = GitClient()
            called_args = []
            orig_run = client.run

            def spy_run(args, **kwargs):
                called_args.append(list(args))
                return orig_run(args, **kwargs)

            with mock.patch.object(client, "run", side_effect=spy_run):
                svc = PatchService(git=client)
                result = svc.sync_meta_commits(
                    "main", f"{hashes['base']}..HEAD", repo=str(repo), dry_run=True
                )

            self.assertEqual(result["matched"], 2)
            self.assertFalse(result["applied"])
            # Assert zero per-commit `git log -1` calls!
            log_minus_1_calls = [a for a in called_args if "-1" in a]
            self.assertEqual(log_minus_1_calls, [])
            no_walk_calls = [a for a in called_args if "--no-walk" in a]
            self.assertEqual(len(no_walk_calls), 1)
            authors = {c["title"]: c["new_author"] for c in result["changes"]}
            self.assertEqual(authors["mm: fix page leak"], "Alice Orig <alice@kernel.org>")
            self.assertEqual(authors["sched: improve wakeup"], "Bob Orig <bob@kernel.org>")

    def test_rewrite_messages_formats_dry_run_and_apply_plus_native_parity(self) -> None:
        h = "a" * 40
        msg = "mm: fix page leak\n\ncategory: bugfix\nbugzilla: #123\n-----\n\nBody text.\n"
        zj_up = rewrite_commit_message(msg, h, "upstream", "zj")
        self.assertIn(f"commit {h} upstream.", zj_up)
        self.assertNotIn("category:", zj_up)

        zj_oe = rewrite_commit_message(msg, h, "openEuler", "zj")
        self.assertTrue(zj_oe.startswith("downstream: mm: fix page leak\n"))

        tx_up = rewrite_commit_message(msg, h, "upstream", "tx")
        self.assertIn(f"[Upstream commit {h}]", tx_up)

        al_oe = rewrite_commit_message(msg, h, "openEuler", "al", anbz_line="ANBZ: #999")
        self.assertIn("ANBZ: #999", al_oe)
        self.assertIn(f"commit {h} openEuler.", al_oe)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "repo"
            repo.mkdir()
            hashes = _init_sample_repo(repo)

            linux_log = tmp_path / "linux.log"
            oe_log = tmp_path / "oe.log"
            titles_file = tmp_path / "titles.txt"

            h_up = "1" * 40
            h_old = "2" * 40
            h_rev = "3" * 40
            h_oe = "4" * 40
            # Include exact Revert pair to test disambiguation
            linux_log.write_text(
                f"{h_up} mm: fix page leak\n"
                f'{h_rev} Revert "mm: fix page leak"\n'
                f"{h_old} mm: fix page leak\n",
                encoding="utf-8",
            )
            oe_log.write_text(
                f"commit {h_oe}\nAuthor: Dev <d@e.com>\n\n    sched: improve wakeup\n",
                encoding="utf-8",
            )
            titles_file.write_text(
                "mm: fix page leak\nsched: improve wakeup\n", encoding="utf-8"
            )

            # Verify Python vs Native Go parse-git-log parity when native binary exists
            py_idx = PythonGitIndexBackend().parse_git_log(oe_log)
            self.assertEqual(py_idx["sched: improve wakeup"], [h_oe])
            if find_native_binary() is not None:
                native_idx = NativeGitIndexBackend().parse_git_log(oe_log)
                self.assertEqual(native_idx, py_idx)
                self.assertEqual(
                    NativeGitIndexBackend().parse_git_log(linux_log),
                    PythonGitIndexBackend().parse_git_log(linux_log),
                )

            # Dry run via CLI --format json
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "backport.py"),
                    "patch",
                    "rewrite-messages",
                    "-f",
                    "tx",
                    "-t",
                    str(titles_file),
                    "-l",
                    str(linux_log),
                    "-o",
                    str(oe_log),
                    "-C",
                    str(repo),
                    "-n",
                    "--format",
                    "json",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            dry_payload = json.loads(proc.stdout)
            self.assertEqual(dry_payload["would"], 2)
            self.assertEqual(dry_payload["failed"], 0)

            # Actual apply in isolated temp repo via MessageRewriteService
            svc = MessageRewriteService()
            report = svc.rewrite_messages(
                vendor_format="tx",
                titles_file=titles_file,
                openeuler_log=oe_log,
                linux_log=linux_log,
                repo=repo,
                commit_range=f"{hashes['base']}..HEAD",
                dry_run=False,
            )
            self.assertTrue(report.applied, msg=report.error)
            self.assertEqual(report.success, 2)
            head_msg = _git(repo, "log", "-1", "--format=%B", "HEAD")
            self.assertIn(f"commit {h_oe} openEuler", head_msg)
            prev_msg = _git(repo, "log", "-1", "--format=%B", "HEAD~1")
            self.assertIn(f"[Upstream commit {h_up}]", prev_msg)


if __name__ == "__main__":
    unittest.main()
