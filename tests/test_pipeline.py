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


# --- retries, time fallback, IGDB, rate-limit rounds ---------------------

from datetime import date, timedelta


def test_time_falls_back_to_main_extra_then_all_styles():
    v = cell_values(row(), HltbOutcome(Status.FOUND, cand(main_story=0.0, main_extra=9.6, all_styles=8.0)), None)
    assert v["Time to Beat"] == 9.5
    v = cell_values(row(), HltbOutcome(Status.FOUND, cand(main_story=0.0, main_extra=0.0, all_styles=8.1)), None)
    assert v["Time to Beat"] == 8.0


async def test_not_found_stays_blank_until_given_up(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Cecilia", "Steam", None, "Action", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))
    nf = HltbOutcome(Status.NOT_FOUND)
    d0 = date(2026, 12, 1)
    first = await run(str(book), None, False, hltb=FakeHltb(nf), genres=FakeGenres(), igdb=None, today=d0)
    assert first.not_found == 1 and first.updates == []
    again = FakeHltb(nf)
    same_day = await run(str(book), None, False, hltb=again, genres=FakeGenres(), igdb=None, today=d0)
    assert again.calls == [] and same_day.deferred == 1           # searched once a day at most
    await run(str(book), None, False, hltb=FakeHltb(nf), genres=FakeGenres(), igdb=None, today=d0 + timedelta(1))
    early = await run(str(book), None, False, hltb=FakeHltb(nf), genres=FakeGenres(), igdb=None, today=d0 + timedelta(2))
    assert early.updates == []                                     # 3 misses but under 30 days
    late = await run(str(book), None, False, hltb=FakeHltb(nf), genres=FakeGenres(), igdb=None, today=d0 + timedelta(30))
    assert late.updates[0].values == {k: "Unknown" for k in ["Year", "Game Id", "Time to Beat", "Score"]}


async def test_found_clears_miss_history(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Zoop", "SNES", None, "Puzzle", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))
    await run(str(book), None, True, hltb=FakeHltb(HltbOutcome(Status.NOT_FOUND)), genres=FakeGenres(), igdb=None,
              today=date(2026, 12, 1))
    await run(str(book), None, True, hltb=FakeHltb(HltbOutcome(Status.FOUND, cand(year=1995))), genres=FakeGenres(),
              igdb=None, today=date(2026, 12, 2))
    saved = json.loads((tmp_path / "game_data_cache.json").read_text(encoding="utf-8"))
    assert "zoop|snes" not in saved.get("miss", {})


async def test_skipped_platform_still_unknown_at_once(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Porklike", "Pico 8", None, "RPG", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))
    s = await run(str(book), None, True, hltb=FakeHltb(HltbOutcome(Status.SKIPPED)), genres=FakeGenres(), igdb=None)
    assert s.updates[0].values["Game Id"] == "Unknown"


class FakeIgdb:
    def __init__(self, result):
        self.result, self.calls = result, []

    async def lookup(self, name, platform, year):
        self.calls.append(name)
        return self.result


async def test_igdb_fills_what_hltb_misses_and_leaves_game_id_blank(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Skelost", "Game Boy Color", None, "RPG", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))
    igdb = FakeIgdb({"name": "Skelost", "Year": 2023, "Score": 81, "Time to Beat": 2.3})
    s = await run(str(book), None, True, hltb=FakeHltb(HltbOutcome(Status.NOT_FOUND)), genres=FakeGenres(), igdb=igdb)
    assert igdb.calls == ["Skelost"] and s.igdb_found == 1
    assert s.updates[0].values == {"Year": 2023, "Time to Beat": 2.25, "Score": 81}


async def test_igdb_not_called_when_hltb_finds(monkeypatch, tmp_path):
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Zoop", "SNES", None, "Puzzle", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))
    igdb = FakeIgdb({"Year": 1})
    await run(str(book), None, True, hltb=FakeHltb(HltbOutcome(Status.FOUND, cand())), genres=FakeGenres(), igdb=igdb)
    assert igdb.calls == []


async def test_rounds_wait_and_rerun_while_rate_limited():
    summaries = [pipeline.RunSummary(rate_limited=True), pipeline.RunSummary(rate_limited=True), pipeline.RunSummary()]
    waits = []

    async def once():
        return summaries.pop(0)

    async def sleep(s):
        waits.append(s)
    result = await pipeline.run_rounds(once, rounds=5, wait=300, sleep=sleep)
    assert waits == [300, 300] and not result[-1].rate_limited and len(result) == 3


async def test_rounds_stop_at_limit():
    async def once():
        return pipeline.RunSummary(rate_limited=True)

    async def sleep(s):
        pass
    assert len(await pipeline.run_rounds(once, rounds=3, wait=1, sleep=sleep)) == 3


async def test_dry_run_does_not_count_a_miss(monkeypatch, tmp_path):   # review finding
    book = tmp_path / "Games.xlsx"
    make_book(book, [["Cecilia", "Steam", None, "Action", None, None, None, "Backlog"]])
    monkeypatch.setattr(pipeline, "write_updates", lambda *a, **k: (0, []))
    d = date(2026, 12, 1)
    await run(str(book), None, True, hltb=FakeHltb(HltbOutcome(Status.NOT_FOUND)), genres=FakeGenres(), igdb=None, today=d)
    real = FakeHltb(HltbOutcome(Status.NOT_FOUND))
    await run(str(book), None, False, hltb=real, genres=FakeGenres(), igdb=None, today=d)
    assert real.calls == ["Cecilia"]
