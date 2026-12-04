"""Decides which cells to fill and runs one enrichment pass over the workbook."""
import asyncio
import json
import os
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from enricher.cache import Cache
from enricher.hltb import HltbClient, HltbOutcome, Status
from enricher.names import clean_name
from enricher.workbook import GameRow, RowUpdate, assert_not_locked, is_blank, read_games, write_updates

HLTB_FIELDS = ["Year", "Game Id", "Time to Beat", "Score"]
_ATTR = {"Year": "year", "Genre": "genre", "Game Id": "game_id", "Time to Beat": "ttb", "Score": "score"}
UNKNOWN = "Unknown"
PRICE_PROMPT_1M, PRICE_COMPLETION_1M = 0.15, 0.60  # gpt-4o-mini, USD per 1M tokens


def _blank(r: GameRow, column: str) -> bool:
    return is_blank(getattr(r, _ATTR[column]))


def needs_hltb(r: GameRow) -> bool:
    return any(_blank(r, c) for c in HLTB_FIELDS)


def needs_genre(r: GameRow) -> bool:
    return _blank(r, "Genre")


def needs_work(r: GameRow) -> bool:
    return needs_hltb(r) or needs_genre(r)


def _quarter_hours(hours: float) -> Any:
    if not hours or hours <= 0:
        return UNKNOWN
    return max(0.25, round(hours * 4) / 4)


def hltb_values(outcome: Optional[HltbOutcome]) -> dict[str, Any]:
    """Values for the four HLTB columns. ERROR (or no outcome) gives {} so the cells stay blank and are retried."""
    if outcome is None or outcome.status is Status.ERROR:
        return {}
    if outcome.status in (Status.NOT_FOUND, Status.SKIPPED):
        return {c: UNKNOWN for c in HLTB_FIELDS}
    c = outcome.candidate
    return {
        "Year": c.year or UNKNOWN,
        "Game Id": c.game_id or UNKNOWN,
        "Time to Beat": _quarter_hours(c.main_story),
        "Score": c.review_score or UNKNOWN,
    }


def cell_values(r: GameRow, hltb: Optional[HltbOutcome], genre: Optional[str],
                cached_hltb: Optional[dict] = None) -> dict[str, Any]:
    """Only the blank cells of r that we now have a value for."""
    values = dict(cached_hltb) if cached_hltb is not None else hltb_values(hltb)
    if genre:
        values["Genre"] = genre
    order = ["Year", "Genre", "Game Id", "Time to Beat", "Score"]
    return {c: values[c] for c in order if c in values and _blank(r, c)}


def find_duplicates(rows: list[GameRow]) -> list[tuple[str, str, list[int]]]:
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for r in rows:
        groups[(clean_name(r.game).lower(), r.platform.strip().lower())].append(r.row)
    return [(g, p, rs) for (g, p), rs in groups.items() if len(rs) > 1]


@dataclass
class RunSummary:
    found: int = 0
    not_found: int = 0
    skipped_platform: int = 0
    errors: int = 0
    from_cache: int = 0
    genre_filled: int = 0
    genre_errors: int = 0
    rows_written: int = 0
    moved_rows: list[RowUpdate] = field(default_factory=list)
    updates: list[RowUpdate] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def cost(self) -> float:
        return (self.prompt_tokens * PRICE_PROMPT_1M + self.completion_tokens * PRICE_COMPLETION_1M) / 1_000_000


def _load_aliases(path: str) -> dict[str, str]:
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _year_hint(r: GameRow) -> Optional[int]:
    return r.year if isinstance(r.year, int) else (int(r.year) if isinstance(r.year, float) else None)


def _default_genres():
    if not os.getenv("OPENAI_API_KEY"):
        print("Genre: OPENAI_API_KEY not set - genres are left blank this run.")
        return None
    from openai import AsyncOpenAI
    from enricher.genres import GenreClassifier
    return GenreClassifier(AsyncOpenAI())


async def _classify(rows: list[GameRow], cache: Cache, genres, summary: RunSummary) -> dict[int, str]:
    """Excel row -> genre, from cache first, then the LLM."""
    result, todo = {}, []
    for r in rows:
        cached = cache.get_genre(r.game)
        if cached:
            result[r.row] = cached
        else:
            todo.append(r)
    if todo and genres is not None:
        answers = await genres.classify([(clean_name(r.game), r.platform) for r in todo])
        for i, r in enumerate(todo):
            if i in answers:
                result[r.row] = answers[i]
                if answers[i] != UNKNOWN:
                    cache.set_genre(r.game, answers[i])
        summary.prompt_tokens += genres.prompt_tokens
        summary.completion_tokens += genres.completion_tokens
    summary.genre_errors = sum(1 for r in todo if r.row not in result)
    summary.genre_filled = len(result)
    return result


async def run(path: str, limit: Optional[int], dry_run: bool, hltb=None, genres="default",
              cache_path: Optional[str] = None, aliases_path: Optional[str] = None) -> RunSummary:
    folder = os.path.dirname(os.path.abspath(path))
    assert_not_locked(path)  # before any network call
    rows = read_games(path)
    for game, platform, at in find_duplicates(rows):
        print(f"Duplicate (not removed): {game} | {platform} at rows {at}")

    queue = [r for r in rows if needs_work(r)]
    if limit:
        queue = queue[:limit]
    summary = RunSummary()
    if not queue:
        print("All games are up to date.")
        return summary
    print(f"Processing {len(queue)} of {len(rows)} rows...")

    cache = Cache(cache_path or os.path.join(folder, "game_data_cache.json"))
    if hltb is None:
        hltb = HltbClient(aliases=_load_aliases(aliases_path or os.path.join(folder, "aliases.json")))
    if genres == "default":
        genres = _default_genres()

    try:
        genre_by_row = await _classify([r for r in queue if needs_genre(r)], cache, genres, summary)

        hltb_rows = [r for r in queue if needs_hltb(r)]
        cached = {r.row: cache.get_hltb(r.game, r.platform) for r in hltb_rows}
        to_fetch = [r for r in hltb_rows if cached[r.row] is None]
        summary.from_cache = len(hltb_rows) - len(to_fetch)

        async def fetch(i: int, r: GameRow) -> HltbOutcome:
            out = await hltb.lookup(r.game, r.platform, _year_hint(r))
            if out.status is Status.FOUND:
                cache.set_hltb(r.game, r.platform, hltb_values(out))  # now, so Ctrl+C later keeps it
            label = out.candidate.name if out.candidate else out.error
            print(f"[{i}/{len(to_fetch)}] {r.game} ({r.platform}): {out.status.value} {label or ''}".rstrip())
            return out

        outcomes = dict(zip([r.row for r in to_fetch],
                            await asyncio.gather(*[fetch(i, r) for i, r in enumerate(to_fetch, 1)])))
        for r in to_fetch:
            out = outcomes[r.row]
            if out.status is Status.FOUND:
                summary.found += 1
            elif out.status is Status.NOT_FOUND:
                summary.not_found += 1
            elif out.status is Status.SKIPPED:
                summary.skipped_platform += 1
            else:
                summary.errors += 1
    finally:
        cache.save()  # also on Ctrl+C / cancellation, so the next run does not repeat finished lookups

    for r in queue:
        values = cell_values(r, outcomes.get(r.row), genre_by_row.get(r.row), cached.get(r.row))
        if values:
            summary.updates.append(RowUpdate(r.row, r.game, r.platform, values))

    if getattr(hltb, "tripped", False):
        print("HLTB started rate limiting, so the remaining lookups were skipped. Run again in a few minutes;"
              " only the blank cells are retried.")
    if dry_run:
        for u in summary.updates:
            print(f"[dry-run] row {u.row} {u.game} ({u.platform}): {u.values}")
    elif summary.updates:
        summary.rows_written, summary.moved_rows = write_updates(path, summary.updates)
    return summary
