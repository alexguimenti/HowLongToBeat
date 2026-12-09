"""Local JSON cache. Genres are keyed by game name; HLTB data and not-found history by game name AND platform."""
import json
import os
from datetime import date
from typing import Optional

from enricher.names import clean_name


def _name_key(name: str) -> str:
    return clean_name(name).lower()


def _hltb_key(name: str, platform: str) -> str:
    return f"{_name_key(name)}|{(platform or '').strip().lower()}"


class Cache:
    def __init__(self, path: str):
        self.path = path
        self.genre: dict[str, str] = {}
        self.hltb: dict[str, dict] = {}
        self.miss: dict[str, dict] = {}  # "name|platform" -> {"count", "first", "last"} of HLTB not-found searches
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            print(f"Cache warning: could not read {self.path} ({e}); starting empty.")
            return
        if isinstance(data, dict) and data.get("version") == 2:
            self.genre = dict(data.get("genre", {}))
            self.hltb = dict(data.get("hltb", {}))
            self.miss = dict(data.get("miss", {}))
        elif isinstance(data, dict):  # v1: {name: {"Genre": ..., "Year": ...}} - keep genres only
            for name, entry in data.items():
                if isinstance(entry, dict) and entry.get("Genre"):
                    self.genre[_name_key(name)] = entry["Genre"]

    def get_genre(self, name: str) -> Optional[str]:
        return self.genre.get(_name_key(name))

    def set_genre(self, name: str, genre: str) -> None:
        self.genre[_name_key(name)] = genre

    def get_hltb(self, name: str, platform: str) -> Optional[dict]:
        return self.hltb.get(_hltb_key(name, platform))

    def set_hltb(self, name: str, platform: str, data: dict) -> None:
        self.hltb[_hltb_key(name, platform)] = data

    def get_miss(self, name: str, platform: str) -> Optional[dict]:
        return self.miss.get(_hltb_key(name, platform))

    def next_miss(self, name: str, platform: str, today: date) -> dict:
        """The miss entry one more not-found search would produce, without storing it (for dry runs)."""
        entry = self.get_miss(name, platform) or {"count": 0, "first": today.isoformat()}
        return {"count": entry["count"] + 1, "first": entry["first"], "last": today.isoformat()}

    def record_miss(self, name: str, platform: str, today: date) -> dict:
        entry = self.next_miss(name, platform, today)
        self.miss[_hltb_key(name, platform)] = entry
        return entry

    def clear_miss(self, name: str, platform: str) -> None:
        self.miss.pop(_hltb_key(name, platform), None)

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 2, "genre": self.genre, "hltb": self.hltb, "miss": self.miss}, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)
