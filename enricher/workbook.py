"""Reads Games.xlsx with openpyxl and writes it ONLY through Excel (COM).

Saving with openpyxl would drop the x14 data validation (Platform dropdown) and other Excel-only features,
so this module never calls openpyxl's save on the real workbook.
"""
import os
import warnings
from dataclasses import dataclass, field
from typing import Any

import openpyxl

COLUMNS = {"Year": 3, "Genre": 4, "Game Id": 5, "Time to Beat": 6, "Score": 7}


class WorkbookLocked(Exception):
    pass


@dataclass
class GameRow:
    row: int
    game: str
    platform: str
    year: Any = None
    genre: Any = None
    game_id: Any = None
    ttb: Any = None
    score: Any = None
    status: Any = None


@dataclass
class RowUpdate:
    row: int
    game: str
    platform: str
    values: dict[str, Any] = field(default_factory=dict)


def is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def read_games(path: str, sheet: str = "Games") -> list[GameRow]:
    """Rows 2+ of the sheet with a non-blank Game; row is the 1-based Excel row number."""
    with warnings.catch_warnings():
        # openpyxl warns about the x14 validation extension it cannot read (read-only mode parses lazily)
        warnings.simplefilter("ignore")
        return _read_rows(path, sheet)


def _read_rows(path: str, sheet: str) -> list[GameRow]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = []
        for i, values in enumerate(wb[sheet].iter_rows(min_row=2, max_col=8, values_only=True), start=2):
            values = list(values) + [None] * (8 - len(values))
            if is_blank(values[0]):
                continue
            game, platform, year, genre, game_id, ttb, score, status = values
            rows.append(GameRow(i, str(game).strip(), str(platform or "").strip(),
                                year, genre, game_id, ttb, score, status))
        return rows
    finally:
        wb.close()


def assert_not_locked(path: str) -> None:
    """Raises WorkbookLocked when Excel has the file open (it creates a ~$<name> owner file next to it)."""
    folder, name = os.path.split(os.path.abspath(path))
    if os.path.exists(os.path.join(folder, "~$" + name)):
        raise WorkbookLocked(f"'{name}' is open in Excel. Close it and run again.")


def write_updates(path: str, updates: list[RowUpdate], sheet: str = "Games") -> tuple[int, list[RowUpdate]]:
    """Writes values into blank cells only. Rows whose Game/Platform moved are skipped and returned."""
    import win32com.client

    assert_not_locked(path)
    app = win32com.client.DispatchEx("Excel.Application")
    app.Visible = False
    app.DisplayAlerts = False
    written, skipped = 0, []
    wb = ws = cell = None
    try:
        wb = app.Workbooks.Open(os.path.abspath(path))
        if wb.ReadOnly:
            raise WorkbookLocked(f"'{os.path.basename(path)}' opened read-only (in use elsewhere). Close it and run again.")
        ws = wb.Worksheets(sheet)
        for upd in updates:
            game = str(ws.Cells(upd.row, 1).Value2 or "").strip()
            platform = str(ws.Cells(upd.row, 2).Value2 or "").strip()
            if game != upd.game or platform != upd.platform:
                skipped.append(upd)
                continue
            changed = False
            for column, value in upd.values.items():
                cell = ws.Cells(upd.row, COLUMNS[column])
                if is_blank(cell.Value2):
                    cell.Value2 = value
                    changed = True
            written += changed
        wb.Save()
    finally:
        # Drop COM references before Quit so Excel can exit cleanly.
        ws = cell = None
        if wb is not None:
            wb.Close(False)
            wb = None
        app.Quit()
    return written, skipped
