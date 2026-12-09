"""IGDB (Twitch) lookups: the fallback for games HowLongToBeat does not list.

Needs TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET (a free app at https://dev.twitch.tv/console/apps).
Gives Year, Score and Time to Beat; never Game Id, which is the HLTB id.
"""
import os
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from enricher.matching import Candidate, pick_best
from enricher.names import clean_name, similarity

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
API = "https://api.igdb.com/v4"

# IGDB platform name -> the HLTB name PLATFORM_MAP uses, so pick_best can compare platforms.
_PLATFORMS = {
    "PC (Microsoft Windows)": "PC", "DOS": "PC", "Xbox Series X|S": "Xbox Series X/S",
    "Super Nintendo Entertainment System": "Super Nintendo", "Nintendo Entertainment System": "NES",
    "Sega Master System/Mark III": "Sega Master System", "TurboGrafx-16/PC Engine": "TurboGrafx-16",
    "Turbografx-16/PC Engine CD": "TurboGrafx-CD", "3DO Interactive Multiplayer": "3DO",
}

Post = Callable[..., Awaitable[Any]]


async def _aiohttp_post(url: str, data: Optional[str] = None, headers: Optional[dict] = None,
                        params: Optional[dict] = None) -> Any:
    import aiohttp
    async with aiohttp.ClientSession() as session:
        async with session.post(url, data=data, headers=headers, params=params,
                                timeout=aiohttp.ClientTimeout(total=30)) as resp:
            resp.raise_for_status()
            return await resp.json()


def _quote(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


class IgdbClient:
    def __init__(self, client_id: str, client_secret: str, post: Optional[Post] = None, threshold: float = 0.85):
        self._id, self._secret = client_id, client_secret
        self._post = post or _aiohttp_post
        self._threshold = threshold
        self._token: Optional[str] = None
        self.disabled = False

    @classmethod
    def from_env(cls) -> Optional["IgdbClient"]:
        cid, secret = os.getenv("TWITCH_CLIENT_ID"), os.getenv("TWITCH_CLIENT_SECRET")
        return cls(cid, secret) if cid and secret else None

    async def _query(self, endpoint: str, body: str) -> list:
        if self._token is None:
            token = await self._post(TOKEN_URL, params={"client_id": self._id, "client_secret": self._secret,
                                                        "grant_type": "client_credentials"})
            self._token = token["access_token"]
        headers = {"Client-ID": self._id, "Authorization": f"Bearer {self._token}"}
        return await self._post(f"{API}/{endpoint}", data=body, headers=headers) or []

    async def lookup(self, name: str, platform: str, year: Optional[int]) -> Optional[dict]:
        """{"name", and whichever of "Year", "Score", "Time to Beat" IGDB has}, or None if not found / failing."""
        if self.disabled:
            return None
        query = clean_name(name)
        try:
            games = await self._query("games", f'search "{_quote(query)}"; '
                                               "fields name,first_release_date,total_rating,platforms.name; limit 10;")
            by_id = {g["id"]: g for g in games}
            cands = []
            for g in games:
                released = g.get("first_release_date") or 0
                cands.append(Candidate(
                    name=g.get("name", ""), game_id=g["id"],
                    year=datetime.fromtimestamp(released, timezone.utc).year if released > 0 else 0,
                    main_story=0.0, review_score=round(g.get("total_rating") or 0),
                    platforms=[_PLATFORMS.get(p.get("name"), p.get("name")) for p in g.get("platforms") or []],
                    similarity=similarity(query, g.get("name", ""))))
            best = pick_best(cands, platform, year, self._threshold)
            if best is None:
                return None
            times = await self._query("game_time_to_beats",
                                      f"fields game_id,hastily,normally,completely; where game_id = {best.game_id};")
        except Exception as e:  # auth, network, quota: stop using IGDB for the rest of the run
            self.disabled = True
            print(f"IGDB: disabled for this run ({type(e).__name__}: {e})")
            return None
        result: dict[str, Any] = {"name": by_id[best.game_id].get("name", best.name)}
        if best.year:
            result["Year"] = best.year
        if best.review_score:
            result["Score"] = best.review_score
        seconds = next((t.get("hastily") or t.get("normally") for t in times), None)
        if seconds:
            result["Time to Beat"] = round(seconds / 3600, 2)
        return result
