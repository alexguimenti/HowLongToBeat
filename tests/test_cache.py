import json

from enricher.cache import Cache


def test_migrates_v1_genres_and_drops_v1_hltb(tmp_path):
    p = tmp_path / "c.json"
    p.write_text('{"zoop": {"Genre": "Puzzle", "Year": "1995", "Game Id": "11597"}}', encoding="utf-8")
    c = Cache(str(p))
    assert c.get_genre("Zoop") == "Puzzle"
    assert c.get_hltb("Zoop", "SNES") is None   # v1 was keyed by name only: unsafe across platforms (RE4 case)


def test_roundtrip(tmp_path):
    p = tmp_path / "c.json"
    c = Cache(str(p))
    c.set_genre("Yoshi’s Crafted World™", "Platformer")
    c.set_hltb("Resident Evil 4", "PS2", {"Year": 2005})
    c.save()
    again = Cache(str(p))
    assert again.get_genre("Yoshi's Crafted World") == "Platformer"
    assert again.get_hltb("resident evil 4", "ps2") == {"Year": 2005}
    assert again.get_hltb("Resident Evil 4", "Xbox Series") is None
    assert json.loads(p.read_text(encoding="utf-8"))["version"] == 2


def test_corrupt_file_starts_empty(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{oops", encoding="utf-8")
    assert Cache(str(p)).get_genre("Zoop") is None


def test_missing_file_starts_empty(tmp_path):
    assert Cache(str(tmp_path / "none.json")).get_genre("Zoop") is None


def test_miss_tracking_roundtrip(tmp_path):
    from datetime import date
    p = tmp_path / "c.json"
    c = Cache(str(p))
    c.record_miss("Cecilia", "Steam", date(2026, 12, 1))
    c.record_miss("Cecilia", "Steam", date(2026, 12, 5))
    c.save()
    again = Cache(str(p))
    assert again.get_miss("Cecilia", "Steam") == {"count": 2, "first": "2026-12-01", "last": "2026-12-05"}
    again.clear_miss("Cecilia", "Steam")
    assert again.get_miss("Cecilia", "Steam") is None
