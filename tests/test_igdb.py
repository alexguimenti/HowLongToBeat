from datetime import datetime, timezone

from enricher.igdb import IgdbClient

TS_2023 = int(datetime(2023, 5, 1, tzinfo=timezone.utc).timestamp())


def fake_post(games, times=None, fail=None):
    calls = []

    async def post(url, data=None, headers=None, params=None):
        calls.append((url, data))
        if fail:
            raise fail
        if "oauth2/token" in url:
            return {"access_token": "tok", "expires_in": 3600}
        if url.endswith("/games"):
            return games
        if url.endswith("/game_time_to_beats"):
            return times or []
        raise AssertionError(url)
    return post, calls


async def test_lookup_returns_year_score_and_main_time():
    post, calls = fake_post(
        [{"id": 9, "name": "Skelost", "first_release_date": TS_2023, "total_rating": 80.6,
          "platforms": [{"name": "Game Boy Color"}]}],
        [{"game_id": 9, "hastily": 8280, "normally": 12000}])
    got = await IgdbClient("id", "secret", post=post).lookup("Skelost", "Game Boy Color", None)
    assert got == {"name": "Skelost", "Year": 2023, "Score": 81, "Time to Beat": 2.3}
    assert 'search "Skelost";' in calls[1][1]
    assert "where game_id = 9;" in calls[2][1]


async def test_missing_fields_are_left_out():   # unreleased game: no date, rating or time yet
    post, _ = fake_post([{"id": 3, "name": "Cecilia"}], [])
    assert await IgdbClient("id", "secret", post=post).lookup("Cecilia", "Steam", None) == {"name": "Cecilia"}


async def test_dissimilar_results_are_ignored():
    post, calls = fake_post([{"id": 3, "name": "Cecilia's Revenge Deluxe Party"}])
    assert await IgdbClient("id", "secret", post=post).lookup("Cecilia", "Steam", None) is None
    assert len(calls) == 2   # no time-to-beat call


async def test_platform_breaks_name_ties():
    post, _ = fake_post([{"id": 1, "name": "Gun", "first_release_date": TS_2023, "platforms": [{"name": "Xbox"}]},
                         {"id": 2, "name": "Gun", "first_release_date": 0, "platforms": [{"name": "PC (Microsoft Windows)"}]}])
    got = await IgdbClient("id", "secret", post=post).lookup("GUN", "Steam", None)
    assert got["name"] == "Gun" and "Year" not in got   # id 2 (PC) won; its 0 date is no data


async def test_error_disables_client_for_the_run(capsys):
    post, calls = fake_post([], fail=RuntimeError("401"))
    client = IgdbClient("id", "secret", post=post)
    assert await client.lookup("A", "Steam", None) is None
    assert await client.lookup("B", "Steam", None) is None
    assert len(calls) == 1 and "IGDB" in capsys.readouterr().out


def test_from_env_needs_both_keys(monkeypatch):
    monkeypatch.delenv("TWITCH_CLIENT_ID", raising=False)
    monkeypatch.setenv("TWITCH_CLIENT_SECRET", "x")
    assert IgdbClient.from_env() is None
    monkeypatch.setenv("TWITCH_CLIENT_ID", "y")
    assert isinstance(IgdbClient.from_env(), IgdbClient)
