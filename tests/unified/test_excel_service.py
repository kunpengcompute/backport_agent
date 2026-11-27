# -*- coding: utf-8 -*-
"""Offline tests for ExcelService (pure logic, missing openpyxl error, and fake workbook)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from backport_agent.core.errors import DependencyError, ValidationError
from backport_agent.services.excel.service import (
    ExcelService,
    format_export_commit,
    split_cell_value,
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
    def __init__(self, title: str, rows: list) -> None:
        self.title = title
        self._cells = {}
        self.row_dimensions = _FakeRowDims()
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

    def iter_rows(self, min_row=1, max_row=None, max_col=None, values_only=False):
        end_r = max_row or self.max_row
        end_c = max_col or self.max_column
        for r in range(min_row, end_r + 1):
            vals = tuple(self.cell(r, c).value for c in range(1, end_c + 1))
            yield vals if values_only else tuple(self.cell(r, c) for c in range(1, end_c + 1))


class _FakeWorkbook:
    def __init__(self, sheets: list) -> None:
        self.worksheets = sheets
        self.saved_to = None
        self.closed = False

    def save(self, path: str) -> None:
        self.saved_to = path
        Path(path).write_bytes(b"fake-xlsx")

    def close(self) -> None:
        self.closed = True


class TestExcelService(unittest.TestCase):
    def test_pure_parsing_helpers(self) -> None:
        self.assertEqual(split_cell_value("a\r\n\nb\rc"), ["a", "b", "c"])
        self.assertEqual(split_cell_value(None), [])
        self.assertEqual(split_cell_value(123), [123])

        self.assertEqual(
            format_export_commit("ABCDEF1234567890; mm: fix leak; extra"),
            "abcdef123456    mm: fix leak",
        )
        # Full-width semicolon support
        self.assertEqual(
            format_export_commit("0123456789abcdef；sched: wakeup"),
            "0123456789ab    sched: wakeup",
        )
        # Too short hash or empty title -> None
        self.assertIsNone(format_export_commit("1234567; short hash"))
        self.assertIsNone(format_export_commit("0123456789abcdef;   "))

    def test_split_and_export_with_fake_openpyxl(self) -> None:
        sheet = _FakeWorksheet(
            "Patches",
            [
                ["ID", "Commit信息"],
                [
                    "P1",
                    "0123456789abcdef; mm: fix leak; author\n"
                    "fedcba9876543210; sched: wakeup; author\n"
                    "0123456789abcdef; mm: fix leak; duplicate\n"
                    "badhash; invalid",
                ],
                ["P2", "single line no split"],
            ],
        )
        no_header_sheet = _FakeWorksheet("Other", [["ColA"], ["val"]])
        wb = _FakeWorkbook([sheet, no_header_sheet])
        fake_openpyxl = SimpleNamespace(load_workbook=lambda *a, **k: wb)

        with tempfile.TemporaryDirectory() as tmp:
            in_xlsx = Path(tmp) / "in.xlsx"
            out_xlsx = Path(tmp) / "out.xlsx"
            out_txt = Path(tmp) / "commits.txt"
            in_xlsx.write_bytes(b"placeholder")

            svc = ExcelService()
            with mock.patch(
                "backport_agent.services.excel.service.require_openpyxl",
                return_value=fake_openpyxl,
            ):
                export_stats = svc.export_commits(in_xlsx, out_txt)
                self.assertEqual(export_stats["commits_exported"], 2)
                self.assertEqual(export_stats["duplicates_skipped"], 1)
                self.assertEqual(export_stats["invalid_commits_skipped"], 2)
                self.assertEqual(export_stats["sheets_skipped"], 1)
                self.assertTrue(wb.closed)
                self.assertEqual(
                    out_txt.read_text(encoding="utf-8").splitlines(),
                    [
                        "0123456789ab    mm: fix leak",
                        "fedcba987654    sched: wakeup",
                    ],
                )

                split_stats = svc.split_workbook(in_xlsx, out_xlsx, progress_interval=0)
                self.assertEqual(split_stats["rows_split"], 1)
                self.assertEqual(split_stats["rows_added"], 3)
                # Row 2..5 should all inherit ID="P1", and original row 3 moved to row 6 with ID="P2"
                self.assertEqual(sheet.cell(2, 1).value, "P1")
                self.assertEqual(sheet.cell(5, 1).value, "P1")
                self.assertEqual(sheet.cell(6, 1).value, "P2")

    def test_validation_and_missing_openpyxl_friendly_error(self) -> None:
        svc = ExcelService()
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.txt"
            bad.write_text("x", encoding="utf-8")
            with self.assertRaises(ValidationError):
                svc.collect_commits(bad)

            good = Path(tmp) / "good.xlsx"
            good.write_bytes(b"x")
            out = Path(tmp) / "out.txt"
            with mock.patch.dict(sys.modules, {"openpyxl": None}):
                with self.assertRaises(DependencyError):
                    svc.export_commits(good, out)

            # Verify CLI --format json returns clean JSON error when openpyxl is unavailable
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "backport.py"),
                    "excel",
                    "export-commits",
                    str(good),
                    str(out),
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
