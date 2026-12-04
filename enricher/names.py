"""Game-name cleanup and the alternative names tried when searching HLTB."""
import re
from difflib import SequenceMatcher

_MARKS = str.maketrans({"™": "", "®": "", "©": "", "’": "'", "‘": "'", "“": '"', "”": '"'})
_EDITION_SUFFIX = re.compile(r"\s*[:\-–]\s*[^:\-–]*\bEdition\s*$", re.IGNORECASE)
_PARENTHETICAL = re.compile(r"\s*\([^()]*\)\s*$")


def clean_name(name: str) -> str:
    """Strips trademark marks, straightens quotes and collapses whitespace."""
    return " ".join(str(name or "").translate(_MARKS).split())


def search_variants(name: str) -> list[str]:
    """Names to search, most specific first: the clean name, then without an edition suffix or trailing (...)."""
    base = clean_name(name)
    variants = [base]
    for pattern in (_EDITION_SUFFIX, _PARENTHETICAL):
        shorter = pattern.sub("", base).strip()
        if shorter and shorter not in variants:
            variants.append(shorter)
    return variants


def _comparable(name: str) -> str:
    return " ".join(re.sub(r"[^0-9a-z+]+", " ", clean_name(name).lower()).split())


def similarity(a: str, b: str) -> float:
    """0..1 name similarity that ignores case and punctuation (the HLTB library's own score is case-sensitive)."""
    return SequenceMatcher(None, _comparable(a), _comparable(b)).ratio()
