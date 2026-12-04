import asyncio
import json

import openpyxl
import pytest

from enricher import pipeline
from enricher.hltb import HltbOutcome, Status
from enricher.matching import Candidate
from enricher.pipeline import cell_values, find_duplicates, run
from enricher.workbook import GameRow, WorkbookLocked


def row(r=2, game="Game", platform="Switch", **kw):
    return GameRow(r, game, platform, kw.get("year"), kw.get("genre"), kw.get("game_id"),
                   kw.get("ttb"), kw.get("score"), "Backlog")


def cand(**kw):
    base = dict(name="Game", game_id=7, year=2020, main_story=5.0, review_score=80,
                platforms=[], similarity=1.0, main_count=1)
    base.update(kw)
    return Candidate(**base)


def test_found_fills_only_blank_cells():
    r = row(year=1995, game_id=None, ttb=None, score=None, genre=None)
    v = cell_values(r, HltbOutcome(Status.FOUND, cand(year=2001, game_id=11597, main_story=0.8, review_score=42)), "Puzzle")
    assert v == {"Game Id": 11597, "Time to Beat": 0.75, "Score": 42, "Genre": "Puzzle"}   # Year kept: not blank


def test_error_writes_nothing():
    assert cell_values(row(), HltbOutcome(Status.ERROR), None) == {}


def test_not_found_and_skipped_write_unknown():
    for s in (Status.NOT_FOUND, Status.SKIPPED):
        assert cell_values(row(), HltbOutcome(s), None) == {k: "Unknown" for k in ["Year", "Game Id", "Time to Beat", "Score"]}


def test_found_zero_values_become_unknown():   # HLTB reports 0 when there is no data
    v = cell_values(row(), HltbOutcome(Status.FOUND, cand(year=0, main_story=0.0, review_score=0)), None)
    assert v["Year"] == v["Time to Beat"] == v["Score"] == "Unknown"


def test_tiny_time_rounds_up_to_a_quarter():
    v = cell_values(row(), HltbOutcome(Status.FOUND, cand(main_story=0.1)), None)
    assert v["Time to Beat"] == 0.25


def test_duplicates_reported_not_removed():
    rows = [row(r=2, game="Zoop", platform="SNES"), row(r=3, game="zoop ", platform="SNES")]
    assert find_duplicates(rows) == [("zoop", "snes", [2, 3])]


# --- run() ---------------------------------------------------------------

def make_book(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Games"
    ws.append(["Game", "Platform", "Year", "Genre", "Game Id", "Time to Beat", "Score", "Status"])
    for r in rows:
        ws.append(r)
    wb.save(path)


class FakeHltb:
    def __init__(self, outcome=None, exc=None):
        self.calls, self.outcome, self.exc = [], outcome, exc

    async def lookup(self, name, platform, year):
        self.calls.append(name)
        if self.exc:
            raise self.exc
        return self.outcome


class FakeGenres:
    prompt_tokens = completion_tokens = 0
    errors: list = []

    async def classify(self, items):
        return {i: "Puzzle" for i in range(len(items))}


async def test_locked_file_aborts_before_network(tmp_path):
    (tmp_path / "Games.xlsx").write_bytes(b"")
    (tmp_path / "~$Games.xlsx").write_bytes(b"")
    hltb = FakeHltb(HltbOutcome(Status.NOT_FOUND))
    with pytest.raises(WorkbookLocked):
        await run(str(tmp_path / "Games.xlsx"), limit=None, dry_run=False, hltb=hltb, genres=FakeGenres())
    assert hltb.calls == []


async def test_interrupt_saves_cache_and_skips_write(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Zoop", "SNES", None, "Puzzle", None, None, None, "Backlog"]])
    writes = []
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: writes.append(a) or (0, []))
    with pytest.raises(asyncio.CancelledError):   # what Ctrl+C looks like inside asyncio.run
        await run(str(book), limit=None, dry_run=False,
                  hltb=FakeHltb(exc=asyncio.CancelledError()), genres=FakeGenres())
    assert writes == []
    assert json.loads((tmp_path / "game_data_cache.json").read_text(encoding="utf-8"))["version"] == 2


async def test_dry_run_plans_updates_without_writing(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Zoop", "SNES", None, None, None, None, None, "Backlog"],
                     ["Done", "SNES", 1990, "RPG", 1, 2.0, 70, "Beaten"]])
    writes = []
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: writes.append(a) or (0, []))
    hltb = FakeHltb(HltbOutcome(Status.FOUND, cand(name="Zoop", year=1995, game_id=11597, main_story=0.8, review_score=42)))
    summary = await run(str(book), limit=None, dry_run=True, hltb=hltb, genres=FakeGenres())
    assert writes == [] and hltb.calls == ["Zoop"]
    assert summary.found == 1 and summary.errors == 0
    assert summary.updates[0].values == {"Year": 1995, "Genre": "Puzzle", "Game Id": 11597, "Time to Beat": 0.75, "Score": 42}


async def test_hltb_error_counted_and_cells_left_blank(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Zoop", "SNES", None, "Puzzle", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))
    summary = await run(str(book), limit=None, dry_run=True,
                        hltb=FakeHltb(HltbOutcome(Status.ERROR, error="403")), genres=FakeGenres())
    assert summary.errors == 1 and summary.updates == []


async def test_second_run_uses_cache_not_network(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Zoop", "SNES", None, "Puzzle", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))
    first = FakeHltb(HltbOutcome(Status.FOUND, cand(year=1995)))
    await run(str(book), limit=None, dry_run=True, hltb=first, genres=FakeGenres())
    second = FakeHltb(HltbOutcome(Status.ERROR))
    summary = await run(str(book), limit=None, dry_run=True, hltb=second, genres=FakeGenres())
    assert second.calls == [] and summary.updates[0].values["Year"] == 1995


async def test_interrupt_keeps_lookups_already_finished(monkeypatch, tmp_path):
    # review finding: results finished before Ctrl+C must reach the cache
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Aaa", "SNES", None, "Puzzle", None, None, None, "Backlog"],
                     ["Bbb", "SNES", None, "Puzzle", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))

    class HalfThenCancel:
        tripped = False
        async def lookup(self, name, platform, year):
            if name == "Aaa":
                return HltbOutcome(Status.FOUND, cand(name="Aaa", year=1993))
            await asyncio.sleep(0)
            raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await run(str(book), limit=None, dry_run=False, hltb=HalfThenCancel(), genres=FakeGenres())
    saved = json.loads((tmp_path / "game_data_cache.json").read_text(encoding="utf-8"))["hltb"]
    assert saved["aaa|snes"]["Year"] == 1993
