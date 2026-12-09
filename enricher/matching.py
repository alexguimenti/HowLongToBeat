"""Chooses the right HLTB search result for a spreadsheet row."""
from dataclasses import dataclass, field
from typing import Any, Optional

# Spreadsheet platform -> platform names HLTB uses (all checked against live HLTB results on 2026-12-04).
PLATFORM_MAP: dict[str, set[str]] = {
    "SNES": {"Super Nintendo"}, "NES": {"NES"}, "N64": {"Nintendo 64"},
    "Game Boy": {"Game Boy"}, "Game Boy Color": {"Game Boy Color", "Game Boy"},
    "Game Boy Advance": {"Game Boy Advance"}, "Nintendo DS": {"Nintendo DS"},
    "Game Cube": {"Nintendo GameCube"}, "Switch": {"Nintendo Switch", "Nintendo Switch 2"},
    "Mega Drive": {"Sega Mega Drive/Genesis"}, "Master System": {"Sega Master System"},
    "Game Gear": {"Sega Game Gear"}, "Sega Saturn": {"Sega Saturn"}, "Dreamcast": {"Dreamcast"},
    "PS1": {"PlayStation"}, "PlayStation": {"PlayStation"}, "PS2": {"PlayStation 2"},
    "PlayStation 2": {"PlayStation 2"}, "PS3": {"PlayStation 3"}, "PSP": {"PlayStation Portable"},
    "Xbox Series": {"Xbox Series X/S"}, "PC": {"PC"}, "Steam": {"PC"}, "DOS": {"PC"}, "MSX": {"MSX"},
    "Arcade": {"Arcade"}, "MAME": {"Arcade"}, "Neo Geo": {"Neo Geo", "Arcade"},
    "Neo Geo Pocket": {"Neo Geo Pocket", "Neo Geo Pocket Color"},
    "PC Engine": {"TurboGrafx-16"}, "TurboGrafx-CD": {"TurboGrafx-CD"}, "3DO": {"3DO"},
}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


@dataclass
class Candidate:
    name: str
    game_id: int
    year: int
    main_story: float
    review_score: int
    platforms: list[str] = field(default_factory=list)
    similarity: float = 0.0
    main_count: int = 0
    main_extra: float = 0.0
    all_styles: float = 0.0

    @classmethod
    def from_entry(cls, entry: Any) -> "Candidate":
        """Builds a Candidate from a howlongtobeatpy search entry."""
        raw = getattr(entry, "json_content", None) or {}
        return cls(
            name=entry.game_name,
            game_id=_int(entry.game_id),
            year=_int(entry.release_world),
            main_story=float(entry.main_story or 0),
            review_score=_int(entry.review_score),
            platforms=list(entry.profile_platforms or []),
            similarity=float(entry.similarity or 0),
            main_count=_int(raw.get("comp_main_count")),
            main_extra=float(getattr(entry, "main_extra", 0) or 0),
            all_styles=float(getattr(entry, "all_styles", 0) or 0),
        )


def pick_best(cands: list[Candidate], platform: str, year: Optional[int],
              threshold: float = 0.85) -> Optional[Candidate]:
    """Best candidate at or above the similarity threshold: similarity, then platform match, then year, then data volume.

    Platform only breaks similarity ties (e.g. Resident Evil 4 2005 vs 2023 remake); it must never let a sequel
    on the row's platform beat the exact title that HLTB lists for other platforms.
    """
    wanted = PLATFORM_MAP.get(platform, set())
    eligible = [c for c in cands if c.similarity >= threshold]
    if not eligible:
        return None
    return max(eligible, key=lambda c: (
        round(c.similarity, 2),
        bool(wanted & set(c.platforms)),
        -abs(year - c.year) if year else 0,
        c.main_count,
    ))
