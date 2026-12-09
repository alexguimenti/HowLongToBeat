"""HowLongToBeat lookups that report what happened: found, not found, error or skipped."""
import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Awaitable, Callable, Optional

from enricher.matching import Candidate, pick_best
from enricher.names import clean_name, is_subtitled, search_variants, similarity, strip_parenthetical

SKIPPED_PLATFORMS = {"pico 8"}  # not listed on HLTB


def _alias_key(name: str, platform: str) -> str:
    return f"{clean_name(name).lower()}|{(platform or '').strip().lower()}"


class Status(Enum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    ERROR = "error"
    SKIPPED = "skipped"


@dataclass
class HltbOutcome:
    status: Status
    candidate: Optional[Candidate] = None
    error: str = ""


class HltbClient:
    def __init__(self, search: Optional[Callable[[str], Awaitable[Optional[list]]]] = None,
                 aliases: Optional[dict[str, str]] = None, concurrency: int = 2,
                 retries: int = 3, backoff: float = 5.0, threshold: float = 0.85,
                 max_consecutive_errors: int = 5):
        if search is None:
            from howlongtobeatpy import HowLongToBeat
            # 0.0: keep every result; the library filters with a case-sensitive score, we re-score below
            search = HowLongToBeat(0.0).async_search
        self._search = search
        self._aliases = {_alias_key(*k.rsplit("|", 1)): v for k, v in (aliases or {}).items() if "|" in k}
        self._semaphore = asyncio.Semaphore(concurrency)
        self._retries = retries
        self._backoff = backoff
        self._threshold = threshold
        # HLTB blocks the IP for a few minutes after a burst (each library search is ~4 HTTP calls).
        # After this many failed searches in a row we stop calling it; those rows stay blank for the next run.
        self._max_errors = max_consecutive_errors
        self._consecutive_errors = 0
        self.tripped = False

    async def _search_with_retries(self, query: str) -> list:
        """Returns the result list; raises the last error once every retry failed. None counts as a failure."""
        if self.tripped:
            raise RuntimeError("skipped: HLTB is rate limiting, stopped calling it this run")
        last_error = "no response"
        for attempt in range(self._retries):
            try:
                async with self._semaphore:
                    results = await self._search(query)
                if results is not None:
                    self._consecutive_errors = 0
                    return results
                last_error = "no response (None)"
            except Exception as e:  # network, HTTP 403/429, parsing
                last_error = f"{type(e).__name__}: {e}"
            if attempt < self._retries - 1 and self._backoff:
                await asyncio.sleep(self._backoff * 2 ** attempt)
        self._consecutive_errors += 1
        if self._consecutive_errors >= self._max_errors:
            self.tripped = True
        raise RuntimeError(last_error)

    async def lookup(self, name: str, platform: str, year: Optional[int]) -> HltbOutcome:
        if (platform or "").strip().lower() in SKIPPED_PLATFORMS:
            return HltbOutcome(Status.SKIPPED)
        queries = search_variants(name)
        alias = self._aliases.get(_alias_key(name, platform))
        if alias:
            queries = [alias] + [q for q in queries if q != alias]
        error = ""
        for query in queries:
            try:
                results = await self._search_with_retries(query)
            except RuntimeError as e:
                error = str(e)
                continue
            cands = []
            for r in results:
                cand = Candidate.from_entry(r)
                # HLTB keeps alternative names as one comma-separated string: score each one on its own
                names = [cand.name, strip_parenthetical(cand.name)] + (getattr(r, "game_alias", "") or "").split(",")
                cand.similarity = max(similarity(query, n) for n in names if n.strip())
                cands.append(cand)
            best = pick_best(cands, platform, year, self._threshold)
            if best:
                return HltbOutcome(Status.FOUND, best)
            # the row has the short title and HLTB adds a subtitle: accept it only when there is exactly one
            subtitled = [c for c in cands if is_subtitled(query, c.name)]
            if len(subtitled) == 1:
                return HltbOutcome(Status.FOUND, subtitled[0])
        return HltbOutcome(Status.ERROR, error=error) if error else HltbOutcome(Status.NOT_FOUND)
