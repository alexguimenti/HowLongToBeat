import json
from types import SimpleNamespace

from enricher.genres import ALLOWED_GENRES, GenreClassifier, build_messages, parse_reply


def test_allowed_genres_are_the_22():
    assert len(ALLOWED_GENRES) == 22 and "Metroidvania" in ALLOWED_GENRES and "Unknown" not in ALLOWED_GENRES


def test_prompt_numbers_items_with_platform():
    user = build_messages([("Zoop", "SNES"), ("Skelost", "Game Boy Color")])[-1]["content"]
    assert "1. Zoop (SNES)" in user and "2. Skelost (Game Boy Color)" in user


def test_parse_keeps_valid_only():
    assert parse_reply('{"1": "Puzzle", "2": "Dancing", "3": "RPG", "9": "RPG"}', 3) == {1: "Puzzle", 3: "RPG"}


def test_parse_accepts_unknown():
    assert parse_reply('{"1": "Unknown"}', 1) == {1: "Unknown"}


def test_parse_garbage_is_empty():
    assert parse_reply("not json", 2) == {}


class FakeClient:
    """Mirrors client.chat.completions.create; answers 'Puzzle' for every numbered line, fails on the call listed in fail_on."""
    def __init__(self, fail_on=()):
        self.calls = 0
        self.fail_on = set(fail_on)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kw):
        self.calls += 1
        user = kw["messages"][-1]["content"]
        if any(f"{name} (" in user for name in self.fail_on):
            raise RuntimeError("500")
        n = sum(1 for line in user.splitlines() if line[:1].isdigit())
        content = json.dumps({str(i): "Puzzle" for i in range(1, n + 1)})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                               usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))


async def test_classify_maps_back_to_zero_based_positions():
    items = [(f"G{i}", "SNES") for i in range(5)]
    got = await GenreClassifier(FakeClient(), batch_size=2).classify(items)
    assert got == {i: "Puzzle" for i in range(5)}


async def test_classify_batch_error_leaves_batch_missing():
    items = [("A", "SNES"), ("B", "SNES"), ("C", "SNES"), ("D", "SNES")]
    clf = GenreClassifier(FakeClient(fail_on={"C"}), batch_size=2)
    got = await clf.classify(items)
    assert got == {0: "Puzzle", 1: "Puzzle"}
    assert clf.prompt_tokens == 10 and clf.completion_tokens == 5
