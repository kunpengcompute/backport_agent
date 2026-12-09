# -*- coding: utf-8 -*-
"""Offline tests for ExcelService (patch-list cleaning, commit export, magic detection, legacy split)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from backport_agent.core.errors import BackportError, DependencyError, ValidationError
from backport_agent.services.excel.service import (
    OLE2_MAGIC,
    ZIP_MAGIC_PREFIX,
    ExcelService,
    clean_sheet_rows,
    detect_book_kind,
    format_export_commit,
    split_cell_value,
    split_commit_blocks,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakeCell:
    def __init__(self, value=None) -> None:
        self.value = value
        self._style = {"font": "default"}
        self.number_format = "General"
        self.alignment = {"wrap": False}
        self.protection = {"locked": True}
        self.hyperlink = None
        self.comment = None


class _FakeRowDim:
    def __init__(self) -> None:
        self.height = 15
        self.hidden = False
        self.outlineLevel = 0
        self.collapsed = False


class _FakeRowDims(dict):
    def __missing__(self, key):
        dim = _FakeRowDim()
        self[key] = dim
        return dim


class _FakeWorksheet:
    def __init__(self, title: str, rows: list = None) -> None:
        self.title = title
        self._cells = {}
        self.row_dimensions = _FakeRowDims()
        self.appended_rows = []
        rows = rows or []
        self.max_row = len(rows)
        self.max_column = max((len(r) for r in rows), default=0)
        for r_idx, row in enumerate(rows, start=1):
            for c_idx, val in enumerate(row, start=1):
                self._cells[(r_idx, c_idx)] = _FakeCell(val)

    def cell(self, row: int, column: int) -> _FakeCell:
        if (row, column) not in self._cells:
            self._cells[(row, column)] = _FakeCell(None)
        if row > self.max_row:
            self.max_row = row
        if column > self.max_column:
            self.max_column = column
        return self._cells[(row, column)]

    def append(self, row: list) -> None:
        self.appended_rows.append(list(row))

    def iter_rows(self, min_row=1, max_row=None, max_col=None, values_only=False):
        end_r = max_row or self.max_row
        end_c = max_col or self.max_column
        for r in range(min_row, end_r + 1):
            vals = tuple(self.cell(r, c).value for c in range(1, end_c + 1))
            yield vals if values_only else tuple(
                self.cell(r, c) for c in range(1, end_c + 1)
            )


class _FakeWorkbook:
    def __init__(self, sheets: list = None) -> None:
        self.worksheets = list(sheets) if sheets is not None else [_FakeWorksheet("Sheet")]
        self.active = self.worksheets[0]
        self.saved_to = None
        self.closed = False

    def create_sheet(self, title: str = "Sheet") -> _FakeWorksheet:
        ws = _FakeWorksheet(title)
        self.worksheets.append(ws)
        return ws

    def save(self, path: str) -> None:
        self.saved_to = path
        Path(path).write_bytes(ZIP_MAGIC_PREFIX + b"\x03\x04fake-xlsx")

    def close(self) -> None:
        self.closed = True


class _FakeXlrdSheet:
    def __init__(self, name: str, rows: list) -> None:
        self.name = name
        self._rows = rows
        self.nrows = len(rows)
        self.ncols = max((len(r) for r in rows), default=0)

    def cell_value(self, r: int, c: int):
        row = self._rows[r]
        return row[c] if c < len(row) else ""


class _FakeXlrdBook:
    def __init__(self, sheets: list) -> None:
        self._sheets = sheets

    def sheets(self):
        return self._sheets


class _FakeXlwtSheet:
    def __init__(self, name: str) -> None:
        self.name = name
        self.cells = {}

    def write(self, r: int, c: int, value) -> None:
        self.cells[(r, c)] = value


class _FakeXlwtWorkbook:
    def __init__(self) -> None:
        self.sheets = []

    def add_sheet(self, name: str) -> _FakeXlwtSheet:
        ws = _FakeXlwtSheet(name)
        self.sheets.append(ws)
        return ws

    def save(self, path: str) -> None:
        Path(path).write_bytes(OLE2_MAGIC + b"fake-xls")


class TestExcelService(unittest.TestCase):
    def test_pure_parsing_and_block_splitting(self) -> None:
        self.assertEqual(split_cell_value("a\r\n\nb\rc"), ["a", "b", "c"])
        self.assertEqual(split_cell_value(None), [])
        self.assertEqual(split_cell_value(123), [123])

        self.assertEqual(
            format_export_commit("ABCDEF1234567890; mm: fix leak; extra"),
            "abcdef123456    mm: fix leak",
        )
        self.assertEqual(
            format_export_commit("0123456789abcdef；sched: wakeup"),
            "0123456789ab    sched: wakeup",
        )
        self.assertIsNone(format_export_commit("1234567; short hash"))
        self.assertIsNone(format_export_commit("0123456789abcdef;   "))

        # Multi-block splitting with wrapped continuation lines inside one cell
        blocks = split_commit_blocks(
            "0123456789abcdef; mm: first line\n"
            "continued title; 2026-01-01; 10\n"
            "abcd; short hash patch; extra"
        )
        self.assertEqual(len(blocks), 2)
        self.assertIn("continued title", blocks[0])
        self.assertTrue(blocks[1].startswith("abcd;"))

    def test_clean_sheet_rows_wrapped_rows_dedup_and_module_strip(self) -> None:
        rows = [
            ["AR编号", "AR子编号", "版本模块", "Commit信息"],
            [
                "AR1",
                "SUB1",
                "kernel\n\n",
                "0123456789abcdef; mm: wrapped title part1",
            ],
            [
                "AR_IGNORED",
                "SUB_IGNORED",
                "other",
                "part2; 2026-01-01; 5",  # continuation row -> merges into AR1/SUB1
            ],
            ["AR2", "SUB2", "net\n", ""],  # empty Commit信息 -> dropped
            [
                "AR1",
                "SUB1",
                "kernel",
                "0123456789abcdef; mm: wrapped title part1\npart2; 2026-01-02",  # dup AR+msg -> skipped
            ],
            [
                "AR2",
                "SUB2",
                "net\n",
                "0123456789abcdef; mm: wrapped title part1\npart2\n"
                "fedcba9876543210; sched: wakeup; 2026-01-03",
            ],
            [
                "AR3",
                "SUB3",
                "mm",
                "abcd12; short hash kept in full table",
            ],
        ]
        seen = set()
        result = clean_sheet_rows("Patches", rows, seen)
        self.assertIsNotNone(result)
        out_headers, out_rows = result
        self.assertEqual(
            out_headers,
            ["AR编号", "AR子编号", "版本模块", "commit id", "commit信息"],
        )
        # 4 rows: AR1 merged commit, AR2 same commit (diff AR), AR2 wakeup, AR3 short hash
        self.assertEqual(len(out_rows), 4)
        self.assertEqual(out_rows[0][0], "AR1")
        self.assertEqual(out_rows[0][2], "kernel")  # trailing newlines stripped
        self.assertEqual(out_rows[0][3], "0123456789abcdef")
        self.assertEqual(out_rows[0][4], "mm: wrapped title part1\npart2")
        self.assertEqual(out_rows[2][3], "fedcba9876543210")
        self.assertEqual(out_rows[3][3], "abcd12")

    def test_clean_workbook_modes_formats_and_magic_detection(self) -> None:
        sheet_rows = [
            ["AR编号", "AR子编号", "版本模块", "Commit信息"],
            [
                "AR1",
                "S1",
                "kernel\n",
                "0123456789ABCDEF; mm: fix leak; author\n"
                "fedcba9876543210; sched: wakeup; author",
            ],
            [
                "AR2",
                "S2",
                "kernel",
                "0123456789abcdef; mm: fix leak; dup across AR",
            ],
            [
                "AR3",
                "S3",
                "mm",
                "abcd12; short hash commit",
            ],
        ]
        in_sheet = _FakeWorksheet("Patches", sheet_rows)
        no_header_sheet = _FakeWorksheet("Other", [["ColA"], ["val"]])
        in_wb = _FakeWorkbook([in_sheet, no_header_sheet])
        created_wbs = []

        def _make_wb():
            wb = _FakeWorkbook()
            created_wbs.append(wb)
            return wb

        fake_openpyxl = SimpleNamespace(
            load_workbook=lambda *a, **k: in_wb,
            Workbook=_make_wb,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # Test .xls-named ZIP workbook (magic-detected as zip -> read via openpyxl temp copy)
            fake_xls_zip = tmp_path / "renamed.xls"
            fake_xls_zip.write_bytes(ZIP_MAGIC_PREFIX + b"\x03\x04content")
            self.assertEqual(detect_book_kind(fake_xls_zip), "zip")

            out_full_txt = tmp_path / "full.txt"
            out_dedup_txt = tmp_path / "dedup.txt"
            out_commits_txt = tmp_path / "commits.txt"
            out_commits_xlsx = tmp_path / "commits.xlsx"

            svc = ExcelService()
            with mock.patch(
                "backport_agent.services.excel.service.require_openpyxl",
                return_value=fake_openpyxl,
            ):
                # 1) Full table -> .txt (keeps both AR1 and AR2 rows for same commit + short hash)
                stats_full = svc.clean_workbook(fake_xls_zip, out_full_txt)
                self.assertEqual(stats_full["rows_output"], 4)
                full_lines = out_full_txt.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(full_lines), 5)  # header + 4 rows
                self.assertIn("commit id\tcommit信息", full_lines[0])

                # 2) Full table with -d/--dedup -> .txt (dedups AR2 duplicate commit, keeps short hash)
                stats_dedup = svc.clean_workbook(
                    fake_xls_zip, out_dedup_txt, commit_dedup=True
                )
                self.assertEqual(stats_dedup["rows_output"], 3)
                dedup_lines = out_dedup_txt.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(dedup_lines), 4)  # header + 3 rows
                self.assertTrue(any("abcd12" in ln for ln in dedup_lines))

                # 3) -c/--commits -> .txt (12-char hash + 4 spaces + title; skips <12-char hash)
                stats_c_txt = svc.clean_workbook(
                    fake_xls_zip, out_commits_txt, commits_only=True
                )
                self.assertEqual(stats_c_txt["commits_exported"], 2)
                self.assertEqual(stats_c_txt["duplicates_skipped"], 1)
                self.assertEqual(stats_c_txt["invalid_commits_skipped"], 1)
                self.assertEqual(
                    out_commits_txt.read_text(encoding="utf-8").splitlines(),
                    [
                        "0123456789ab    mm: fix leak",
                        "fedcba987654    sched: wakeup",
                    ],
                )

                # 4) -c/--commits -> .xlsx (single 'commits' sheet with 2 columns)
                svc.clean_workbook(fake_xls_zip, out_commits_xlsx, commits_only=True)
                written_wb = created_wbs[-1]
                self.assertEqual(written_wb.active.title, "commits")
                self.assertEqual(
                    written_wb.active.appended_rows,
                    [
                        ["commit id", "commit信息"],
                        ["0123456789ab", "mm: fix leak"],
                        ["fedcba987654", "sched: wakeup"],
                    ],
                )

                # 5) export_commits uses the unified cleaning pipeline too
                out_exp = tmp_path / "exp.txt"
                exp_stats = svc.export_commits(fake_xls_zip, out_exp)
                self.assertEqual(exp_stats["commits_exported"], 2)
                self.assertEqual(exp_stats["sheets_skipped"], 1)
                self.assertEqual(
                    out_exp.read_text(encoding="utf-8").splitlines(),
                    [
                        "0123456789ab    mm: fix leak",
                        "fedcba987654    sched: wakeup",
                    ],
                )

    def test_ole2_xls_read_and_write_via_xlrd_xlwt(self) -> None:
        ole2_rows = [
            ["AR编号", "Commit信息"],
            ["AR1", "0123456789abcdef; mm: ole2 test"],
        ]
        fake_xlrd = SimpleNamespace(
            open_workbook=lambda _p: _FakeXlrdBook([_FakeXlrdSheet("S1", ole2_rows)])
        )
        created_xlwt = []

        def _make_xlwt():
            wb = _FakeXlwtWorkbook()
            created_xlwt.append(wb)
            return wb

        fake_xlwt = SimpleNamespace(Workbook=_make_xlwt)

        with tempfile.TemporaryDirectory() as tmp:
            in_xls = Path(tmp) / "legacy.xls"
            out_xls = Path(tmp) / "cleaned.xls"
            in_xls.write_bytes(OLE2_MAGIC + b"body")
            self.assertEqual(detect_book_kind(in_xls), "ole2")

            svc = ExcelService()
            with (
                mock.patch(
                    "backport_agent.services.excel.service.require_xlrd",
                    return_value=fake_xlrd,
                ),
                mock.patch(
                    "backport_agent.services.excel.service.require_xlwt",
                    return_value=fake_xlwt,
                ),
            ):
                stats = svc.clean_workbook(in_xls, out_xls, commits_only=True)
                self.assertEqual(stats["commits_exported"], 1)
                self.assertTrue(out_xls.exists())
                self.assertEqual(created_xlwt[0].sheets[0].cells[(1, 0)], "0123456789ab")
                self.assertEqual(created_xlwt[0].sheets[0].cells[(1, 1)], "mm: ole2 test")

    def test_legacy_split_workbook_preserved(self) -> None:
        sheet = _FakeWorksheet(
            "Patches",
            [
                ["ID", "Commit信息"],
                ["P1", "line1\nline2\nline3"],
                ["P2", "single"],
            ],
        )
        wb = _FakeWorkbook([sheet])
        fake_openpyxl = SimpleNamespace(load_workbook=lambda *a, **k: wb)
        with tempfile.TemporaryDirectory() as tmp:
            in_xlsx = Path(tmp) / "in.xlsx"
            out_xlsx = Path(tmp) / "out.xlsx"
            in_xlsx.write_bytes(ZIP_MAGIC_PREFIX + b"x")
            svc = ExcelService()
            with mock.patch(
                "backport_agent.services.excel.service.require_openpyxl",
                return_value=fake_openpyxl,
            ):
                stats = svc.split_workbook(in_xlsx, out_xlsx, progress_interval=0)
                self.assertEqual(stats["rows_split"], 1)
                self.assertEqual(stats["rows_added"], 2)
                self.assertEqual(sheet.cell(2, 1).value, "P1")
                self.assertEqual(sheet.cell(4, 1).value, "P1")
                self.assertEqual(sheet.cell(5, 1).value, "P2")

    def test_validation_unrecognized_magic_and_missing_deps(self) -> None:
        svc = ExcelService()
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.csv"
            bad.write_text("x", encoding="utf-8")
            with self.assertRaises(ValidationError):
                svc.collect_commits(bad)

            unknown_magic = Path(tmp) / "corrupt.xlsx"
            unknown_magic.write_bytes(b"NOT_A_VALID_HEADER")
            with self.assertRaises(BackportError):
                svc.collect_commits(unknown_magic)

            good_zip = Path(tmp) / "good.xlsx"
            good_zip.write_bytes(ZIP_MAGIC_PREFIX + b"\x03\x04dummy")
            out = Path(tmp) / "out.txt"
            with mock.patch.dict(sys.modules, {"openpyxl": None}):
                with self.assertRaises(DependencyError):
                    svc.export_commits(good_zip, out)

            good_ole2 = Path(tmp) / "legacy.xls"
            good_ole2.write_bytes(OLE2_MAGIC + b"dummy")
            with mock.patch.dict(sys.modules, {"xlrd": None}):
                with self.assertRaises(DependencyError):
                    svc.collect_commits(good_ole2)

            # Verify CLI --format json returns clean JSON error when openpyxl is unavailable
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "backport.py"),
                    "excel",
                    "clean",
                    str(good_zip),
                    str(out),
                    "-c",
                    "--format",
                    "json",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                payload = json.loads(proc.stdout)
                self.assertIn("error", payload)


if __name__ == "__main__":
    unittest.main()
