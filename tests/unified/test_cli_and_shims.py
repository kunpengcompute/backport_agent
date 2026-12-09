# -*- coding: utf-8 -*-
"""Tests for unified CLI routing, lazy loading, JSON contract, exit codes, shims, and MCP deprecation."""

import json
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def run_cli(*args: str, script: str = "backport.py") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / script), *args],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )


class TestUnifiedCLIAndShims(unittest.TestCase):
    def test_top_help_and_version(self) -> None:
        proc = run_cli("--help")
        self.assertEqual(proc.returncode, 0)
        for group in ("patch", "branch", "pr", "file", "excel", "spec", "reinstall"):
            self.assertIn(group, proc.stdout)

        ver = run_cli("--version")
        self.assertEqual(ver.returncode, 0)
        self.assertIn("2.0.0", ver.stdout)

    def test_module_entrypoint_zero_install(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "backport_agent", "--help"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("patch", proc.stdout)

    def test_lazy_loading_does_not_import_heavy_modules_on_help(self) -> None:
        code = (
            "import sys\n"
            "from backport_agent.cli.app import main\n"
            "rc = main(['--help'])\n"
            "assert rc == 0\n"
            "forbidden = ['openpyxl', 'mcp', 'specdeps', "
            "'backport_agent.cli.commands.patch_cmd', "
            "'backport_agent.cli.commands.branch_cmd', "
            "'backport_agent.services.excel.service']\n"
            "loaded = [m for m in forbidden if m in sys.modules]\n"
            "assert not loaded, f'Unexpected eager imports: {loaded}'\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_unknown_group_validation_exit_code_2_and_json(self) -> None:
        proc = run_cli("--format", "json", "nonexistent")
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["exit_code"], 2)
        self.assertEqual(payload["error_type"], "ValidationError")

    def test_all_subcommand_helps(self) -> None:
        cases = [
            ("patch", "--help"),
            ("patch", "check", "--help"),
            ("patch", "cherry-pick", "--help"),
            ("patch", "sync-meta", "--help"),
            ("patch", "rewrite-messages", "--help"),
            ("pr", "stats", "--help"),
            ("file", "check", "--help"),
            ("excel", "clean", "--help"),
            ("excel", "split", "--help"),
            ("excel", "export-commits", "--help"),
            ("spec", "--help"),
            ("spec", "topology", "--help"),
            ("reinstall", "--help"),
            ("reinstall", "txt-to-json", "--help"),
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                proc = run_cli(*argv)
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_reinstall_txt_to_json_passthrough(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            txt_path = Path(tmp) / "reinstall.txt"
            out_path = Path(tmp) / "reinstall-input.json"
            txt_path.write_text(
                "packages:\n  demo-pkg\npaths:\n  /tmp/rpms\n",
                encoding="utf-8",
            )
            proc = run_cli(
                "reinstall",
                "txt-to-json",
                "--input",
                str(txt_path),
                "--out",
                str(out_path),
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(data["upgrade_packages"], ["demo-pkg"])
            self.assertEqual(data["upgrade_paths"], ["/tmp/rpms"])

    def test_legacy_shims_help_and_imports(self) -> None:
        for script in (
            "patch_tool.py",
            "pr_tool.py",
            "file_check_tool.py",
            "excel_tool.py",
            "rewrite_commit_messages.py",
        ):
            with self.subTest(script=script):
                proc = run_cli("--help", script=script)
                self.assertEqual(proc.returncode, 0, msg=proc.stderr)

        import excel_tool
        import file_check_tool
        import patch_tool
        import pr_tool
        import rewrite_commit_messages

        self.assertTrue(callable(patch_tool.check_commits))
        self.assertTrue(callable(patch_tool.cherry_pick_commits))
        self.assertTrue(callable(patch_tool.sync_meta_commits))
        self.assertTrue(callable(pr_tool._fetch_pr_stats))
        self.assertTrue(callable(file_check_tool._walk_and_index))
        self.assertTrue(callable(excel_tool.clean_workbook))
        self.assertTrue(callable(excel_tool.clean_sheet_rows))
        self.assertTrue(callable(excel_tool.split_commit_blocks))
        self.assertTrue(callable(excel_tool.export_commits))
        self.assertTrue(callable(rewrite_commit_messages.rewrite_commit_message))

    def test_mcp_server_deprecation_notice(self) -> None:
        proc = run_cli("--help", script="mcp_server.py")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("DEPRECATED", proc.stdout)

        import mcp_server

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            mcp_server.emit_deprecation_warning()
        self.assertTrue(
            any(issubclass(w.category, DeprecationWarning) for w in caught)
        )


if __name__ == "__main__":
    unittest.main()
