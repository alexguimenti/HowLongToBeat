"""Genre classification with an LLM: games are numbered (not keyed by name) and sent with their platform."""
import asyncio
import json
from typing import Any

ALLOWED_GENRES = [
    "Action", "Action Adventure", "Action Platformer", "Action RPG", "Adventure",
    "Beat 'em up", "Fighting", "Metroidvania", "Mini-game", "Pinball", "Platformer",
    "Puzzle", "Puzzle Platformer", "Racing", "RPG", "Run and Gun", "Shoot 'em up",
    "Shooter", "Sports", "Strategy", "Survival Horror", "Visual Novel",
]
_VALID = set(ALLOWED_GENRES) | {"Unknown"}


def build_messages(items: list[tuple[str, str]]) -> list[dict]:
    """items are (name, platform) pairs; the prompt numbers them from 1."""
    system = (
        "You are a video game database expert. Classify each numbered game into exactly ONE genre from this list: "
        f"{', '.join(ALLOWED_GENRES)}. If you do not know the game, answer Unknown. "
        'Respond ONLY with a JSON object mapping each number to its genre, e.g. {"1": "Puzzle", "2": "RPG"}.'
    )
    lines = "\n".join(f"{i}. {name} ({platform})" for i, (name, platform) in enumerate(items, start=1))
    return [{"role": "system", "content": system}, {"role": "user", "content": f"Classify these games:\n{lines}"}]


def parse_reply(text: str, n: int) -> dict[int, str]:
    """1-based number -> genre, keeping only numbers 1..n whose genre is allowed (or Unknown)."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, genre in data.items():
        try:
            idx = int(str(key).strip())
        except ValueError:
            continue
        if 1 <= idx <= n and isinstance(genre, str) and genre.strip() in _VALID:
            out[idx] = genre.strip()
    return out


class GenreClassifier:
    def __init__(self, client: Any, model: str = "gpt-4o-mini", batch_size: int = 20, concurrency: int = 4):
        self._client = client
        self._model = model
        self._batch_size = batch_size
        self._semaphore = asyncio.Semaphore(concurrency)
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.errors: list[str] = []

    async def _classify_batch(self, start: int, batch: list[tuple[str, str]]) -> dict[int, str]:
        async with self._semaphore:
            try:
                completion = await self._client.chat.completions.create(
                    model=self._model, response_format={"type": "json_object"}, messages=build_messages(batch))
            except Exception as e:
                self.errors.append(f"{type(e).__name__}: {e}")
                return {}
        if getattr(completion, "usage", None):
            self.prompt_tokens += completion.usage.prompt_tokens
            self.completion_tokens += completion.usage.completion_tokens
        parsed = parse_reply(completion.choices[0].message.content, len(batch))
        return {start + i - 1: genre for i, genre in parsed.items()}

    async def classify(self, items: list[tuple[str, str]]) -> dict[int, str]:
        """0-based position in items -> genre. A position that is missing failed and should stay blank."""
        starts = range(0, len(items), self._batch_size)
        parts = await asyncio.gather(*[self._classify_batch(s, items[s:s + self._batch_size]) for s in starts])
        return {k: v for part in parts for k, v in part.items()}
