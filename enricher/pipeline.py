"""Decides which cells to fill and runs one enrichment pass over the workbook."""
import asyncio
import json
import os
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Awaitable, Callable, Optional

from enricher.cache import Cache
from enricher.hltb import HltbClient, HltbOutcome, Status
from enricher.names import clean_name
from enricher.workbook import GameRow, RowUpdate, assert_not_locked, is_blank, read_games, write_updates

HLTB_FIELDS = ["Year", "Game Id", "Time to Beat", "Score"]
_ATTR = {"Year": "year", "Genre": "genre", "Game Id": "game_id", "Time to Beat": "ttb", "Score": "score"}
UNKNOWN = "Unknown"
PRICE_PROMPT_1M, PRICE_COMPLETION_1M = 0.15, 0.60  # gpt-4o-mini, USD per 1M tokens
# A game HLTB does not list stays blank (retried at most once a day) until it has been missed this many
# times over at least this many days; only then its remaining HLTB cells become Unknown.
MISS_LIMIT, GIVE_UP_DAYS = 3, 30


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
        # some entries only have Main + Extras or the all-styles average
        "Time to Beat": _quarter_hours(c.main_story or c.main_extra or c.all_styles),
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
    deferred: int = 0          # not found earlier today: not searched again this run
    igdb_found: int = 0
    rate_limited: bool = False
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


def _default_igdb():
    from enricher.igdb import IgdbClient
    return IgdbClient.from_env()


def _given_up(miss: dict, today: date) -> bool:
    return miss["count"] >= MISS_LIMIT and (today - date.fromisoformat(miss["first"])).days >= GIVE_UP_DAYS


def _igdb_values(found: dict) -> dict[str, Any]:
    values = {c: found[c] for c in ("Year", "Score") if found.get(c)}
    if found.get("Time to Beat"):
        values["Time to Beat"] = _quarter_hours(found["Time to Beat"])
    return values


async def run_rounds(once: Callable[[], Awaitable[RunSummary]], rounds: int, wait: float,
                     sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> list[RunSummary]:
    """Runs once(); while HLTB was rate limiting, waits and runs again, up to `rounds` runs in total."""
    results = []
    for i in range(max(1, rounds)):
        results.append(await once())
        if not results[-1].rate_limited or i == rounds - 1:
            break
        print(f"\nWaiting {wait / 60:g} min for HLTB to stop rate limiting (run {i + 2} of {rounds} next)...")
        await sleep(wait)
    return results


async def run(path: str, limit: Optional[int], dry_run: bool, hltb=None, genres="default",
              cache_path: Optional[str] = None, aliases_path: Optional[str] = None,
              igdb="default", today: Optional[date] = None) -> RunSummary:
    today = today or date.today()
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
    if igdb == "default":
        igdb = _default_igdb()

    try:
        genre_by_row = await _classify([r for r in queue if needs_genre(r)], cache, genres, summary)

        hltb_rows = [r for r in queue if needs_hltb(r)]
        cached = {r.row: cache.get_hltb(r.game, r.platform) for r in hltb_rows}
        uncached = [r for r in hltb_rows if cached[r.row] is None]
        summary.from_cache = len(hltb_rows) - len(uncached)
        missed_today = {r.row for r in uncached
                        if (cache.get_miss(r.game, r.platform) or {}).get("last") == today.isoformat()}
        summary.deferred = len(missed_today)
        to_fetch = [r for r in uncached if r.row not in missed_today]
        computed: dict[int, dict] = {}   # values decided here for not-found rows (IGDB and/or Unknown)

        async def fetch(i: int, r: GameRow) -> HltbOutcome:
            out = await hltb.lookup(r.game, r.platform, _year_hint(r))
            label = out.candidate.name if out.candidate else out.error
            if out.status is Status.FOUND:
                cache.set_hltb(r.game, r.platform, hltb_values(out))  # now, so Ctrl+C later keeps it
                cache.clear_miss(r.game, r.platform)
            elif out.status is Status.NOT_FOUND:
                # a dry run must not count a miss, or the real run today would skip the game
                miss = (cache.next_miss if dry_run else cache.record_miss)(r.game, r.platform, today)
                values = {}
                found = await igdb.lookup(r.game, r.platform, _year_hint(r)) if igdb is not None else None
                if found:
                    values = _igdb_values(found)
                    summary.igdb_found += 1
                    label = f"on IGDB as {found.get('name')}"
                if _given_up(miss, today):
                    values = {c: values.get(c, UNKNOWN) for c in HLTB_FIELDS}
                    label = (label or "") + " (gave up on HLTB: Unknown)"
                computed[r.row] = values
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
        precomputed = cached.get(r.row) if cached.get(r.row) is not None else computed.get(r.row)
        values = cell_values(r, outcomes.get(r.row), genre_by_row.get(r.row), precomputed)
        if values:
            summary.updates.append(RowUpdate(r.row, r.game, r.platform, values))

    summary.rate_limited = bool(getattr(hltb, "tripped", False))
    if summary.rate_limited:
        print("HLTB started rate limiting, so the remaining lookups were skipped. Run again in a few minutes;"
              " only the blank cells are retried.")
    if dry_run:
        for u in summary.updates:
            print(f"[dry-run] row {u.row} {u.game} ({u.platform}): {u.values}")
    elif summary.updates:
        summary.rows_written, summary.moved_rows = write_updates(path, summary.updates)
    return summary
