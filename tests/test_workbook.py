import shutil
import zipfile
from pathlib import Path

import openpyxl
import pytest

from enricher.workbook import RowUpdate, WorkbookLocked, assert_not_locked, read_games, write_updates

REAL = Path(__file__).resolve().parent.parent / "Games.xlsx"


def _excel_available() -> bool:
    """Excel registered for COM (checked in the registry, without starting Excel)."""
    try:
        import win32com.client  # noqa: F401
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "Excel.Application"))
        return True
    except Exception:
        return False


def test_read_games_from_fixture(tmp_path):
    p = tmp_path / "g.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Games"
    ws.append(["Game", "Platform", "Year", "Genre", "Game Id", "Time to Beat", "Score", "Status"])
    ws.append(["Zoop", "SNES", 1995, "Puzzle", 11597, 0.75, 42, "Backlog"])
    ws.append(["Tearscape", "Switch", None, None, None, None, None, "Backlog"])
    ws.append([None, None, None, None, None, None, None, None])  # trailing empty row is ignored
    wb.save(p)
    rows = read_games(str(p))
    assert [r.row for r in rows] == [2, 3]
    assert rows[0].year == 1995 and rows[0].ttb == 0.75
    assert rows[1].game == "Tearscape" and rows[1].year is None and rows[1].score is None


def test_lock_file_detected(tmp_path):
    (tmp_path / "Games.xlsx").write_bytes(b"")
    (tmp_path / "~$Games.xlsx").write_bytes(b"")
    with pytest.raises(WorkbookLocked):
        assert_not_locked(str(tmp_path / "Games.xlsx"))


def test_no_lock_file_passes(tmp_path):
    (tmp_path / "Games.xlsx").write_bytes(b"")
    assert_not_locked(str(tmp_path / "Games.xlsx"))


def _clear_cells(path, row, columns):
    import win32com.client
    app = win32com.client.DispatchEx("Excel.Application")
    app.Visible = False
    app.DisplayAlerts = False
    wb = app.Workbooks.Open(str(path))
    for col in columns:
        wb.Worksheets("Games").Cells(row, col).ClearContents()
    wb.Save()
    wb.Close(False)
    wb = None
    app.Quit()


@pytest.mark.excel
@pytest.mark.skipif(not REAL.exists() or not _excel_available(), reason="needs Games.xlsx and Excel")
def test_write_preserves_validation_and_skips_moved_rows(tmp_path):
    p = tmp_path / "Games.xlsx"
    shutil.copy(REAL, p)
    _clear_cells(p, row=2, columns=[3, 7])            # make row 2's Year/Score blank in the temp copy only
    rows = read_games(str(p))
    target = next(r for r in rows if r.row == 2)
    filled = next(r for r in rows if r.row > 3 and r.year is not None)
    good = RowUpdate(target.row, target.game, target.platform, {"Year": 2031, "Score": "Unknown"})
    moved = RowUpdate(target.row + 1, target.game, target.platform, {"Year": 1})          # row no longer holds that game
    no_overwrite = RowUpdate(filled.row, filled.game, filled.platform, {"Year": 1})       # non-blank cell must stay
    written, skipped = write_updates(str(p), [good, moved, no_overwrite])
    assert written == 1 and skipped == [moved]
    after = {r.row: r for r in read_games(str(p))}
    assert after[target.row].year == 2031 and after[target.row].score == "Unknown"
    assert after[filled.row].year == filled.year
    with zipfile.ZipFile(p) as z:
        assert "<x14:dataValidation" in z.read("xl/worksheets/sheet1.xml").decode("utf-8")
