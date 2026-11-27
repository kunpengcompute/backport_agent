# -*- coding: utf-8 -*-
"""Offline tests for FileCheckService, ScandirTargetScanner, OS strategies, and Native fallback."""

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from backport_agent.infra.fs_scanner import (
    FallbackFileScanner,
    NativeBinaryScanner,
    ScandirTargetScanner,
)
from backport_agent.infra.native import find_native_binary
from backport_agent.services.file_check.roots import (
    detect_os_family,
    get_default_roots,
)
from backport_agent.services.file_check.service import FileCheckService

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestFileCheckService(unittest.TestCase):
    def test_scandir_target_filtering_and_native_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "tree"
            sub = root / "lib" / "modules"
            sub.mkdir(parents=True)
            hit_file = sub / "nvme.ko"
            hit_file.write_text("ko", encoding="utf-8")
            (sub / "unrelated_huge_file.so").write_text("so", encoding="utf-8")
            # Symlink to file (same realpath -> should dedupe to 1)
            (root / "nvme.ko").symlink_to(hit_file)
            # Symlink to dir (should not recurse)
            (sub / "loop_dir").symlink_to(root)

            missing = Path(tmp) / "does_not_exist"
            targets = {"nvme.ko", "missing.so"}

            py_scanner = ScandirTargetScanner()
            py_idx, py_warn = py_scanner.scan([root, missing], target_names=targets)
            self.assertIn("nvme.ko", py_idx)
            self.assertEqual(len(py_idx["nvme.ko"]), 1)
            # Crucial optimization assertion: unrelated file is NEVER indexed
            self.assertNotIn("unrelated_huge_file.so", py_idx)
            self.assertEqual(len(py_warn), 1)

            # Verify native Go binary produces identical matches when available
            native_bin = find_native_binary()
            if native_bin is not None:
                native_scanner = NativeBinaryScanner(binary_path=native_bin)
                self.assertTrue(native_scanner.is_available())
                nat_idx, nat_warn = native_scanner.scan(
                    [root, missing], target_names=targets
                )
                self.assertEqual(set(nat_idx.keys()), set(py_idx.keys()))
                self.assertEqual(len(nat_idx["nvme.ko"]), 1)
                self.assertEqual(len(nat_warn), 1)

    def test_fallback_scanner_gracefully_falls_back_when_binary_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "demo.so").write_text("x", encoding="utf-8")
            broken_native = NativeBinaryScanner(binary_path=root / "nonexistent-bin")
            self.assertFalse(broken_native.is_available())

            fallback = FallbackFileScanner(native_scanner=broken_native)
            idx, warnings = fallback.scan([root], target_names={"demo.so"})
            self.assertEqual(fallback.name, "python")
            self.assertIn("demo.so", idx)
            self.assertEqual(warnings, [])

    def test_os_family_detection_and_strategies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            os_rel = Path(tmp) / "os-release"
            os_rel.write_text('ID="openEuler"\nID_LIKE="rhel"\n', encoding="utf-8")
            self.assertEqual(detect_os_family(os_rel), "rpm")

            os_rel.write_text('ID=ubuntu\nID_LIKE=debian\n', encoding="utf-8")
            self.assertEqual(detect_os_family(os_rel), "debian")

            os_rel.write_text('ID=alpine\n', encoding="utf-8")
            self.assertEqual(detect_os_family(os_rel), "generic")

            rpm_roots = get_default_roots("rpm")
            self.assertIn("/usr/libexec", rpm_roots)

    def test_cli_json_and_csv_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "scanroot"
            root.mkdir()
            (root / "libfoo.so").write_text("data", encoding="utf-8")
            names_file = Path(tmp) / "names.txt"
            names_file.write_text("libfoo.so\nlibbar.so\n", encoding="utf-8")
            csv_file = Path(tmp) / "report.csv"

            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "backport.py"),
                    "file",
                    "check",
                    "-i",
                    str(names_file),
                    "--roots",
                    str(root),
                    "--csv",
                    str(csv_file),
                    "--scanner",
                    "python",
                    "--format",
                    "json",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["total"], 2)
            self.assertEqual(payload["found"], 1)
            self.assertEqual(payload["not_found"], 1)
            self.assertEqual(payload["scanner"], "python")

            with csv_file.open("r", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["状态"], "FOUND")
            self.assertEqual(rows[1]["状态"], "NOT_FOUND")

            # Also verify FileCheckService directly
            report = FileCheckService().check_files(
                ["libfoo.so"], roots=[str(root)], scanner_mode="auto"
            )
            self.assertEqual(report.found, 1)


if __name__ == "__main__":
    unittest.main()
