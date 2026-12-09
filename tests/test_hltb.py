from enricher.hltb import HltbClient, Status


class Entry:
    def __init__(self, name, sim=1.0):
        self.game_name, self.game_id, self.release_world, self.main_story = name, 1, 2020, 5.0
        self.review_score, self.profile_platforms, self.similarity = 80, ["Nintendo Switch"], sim
        self.json_content = {"comp_main_count": 3}


def fake(responses):
    """responses: query -> list of results; each result is a list, None, or an Exception to raise."""
    calls = []

    async def search(q):
        calls.append(q)
        seq = responses.get(q, [[]])
        r = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(r, Exception):
            raise r
        return r
    return search, calls


async def test_found_on_second_variant():
    s, calls = fake({"Cult of the Lamb": [[Entry("Cult of the Lamb")]]})
    out = await HltbClient(search=s, backoff=0).lookup("Cult of the Lamb: Cultist Edition", "Switch", None)
    assert out.status is Status.FOUND and out.candidate.name == "Cult of the Lamb"
    assert calls == ["Cult of the Lamb: Cultist Edition", "Cult of the Lamb"]


async def test_not_found_after_all_variants():
    s, _ = fake({})
    out = await HltbClient(search=s, backoff=0).lookup("Nope (Rev A)", "Switch", None)
    assert out.status is Status.NOT_FOUND


async def test_error_after_retries():
    s, calls = fake({"Zoop": [RuntimeError("403")]})
    out = await HltbClient(search=s, backoff=0).lookup("Zoop", "SNES", None)
    assert out.status is Status.ERROR and "403" in out.error
    assert len(calls) == 3


async def test_recovers_on_retry():
    s, calls = fake({"Zoop": [RuntimeError("timeout"), [Entry("Zoop")]]})
    out = await HltbClient(search=s, backoff=0).lookup("Zoop", "SNES", None)
    assert out.status is Status.FOUND and len(calls) == 2


async def test_none_result_counts_as_error():
    s, _ = fake({"Zoop": [None]})
    out = await HltbClient(search=s, backoff=0).lookup("Zoop", "SNES", None)
    assert out.status is Status.ERROR


async def test_low_similarity_only_is_not_found():
    s, _ = fake({"Zoop": [[Entry("Zoop Deluxe Party", sim=0.5)]]})
    out = await HltbClient(search=s, backoff=0).lookup("Zoop", "SNES", None)
    assert out.status is Status.NOT_FOUND


async def test_alias_used_first():
    s, calls = fake({"Skelost GBC": [[Entry("Skelost GBC")]]})
    client = HltbClient(search=s, backoff=0, aliases={"Skelost|Game Boy Color": "Skelost GBC"})
    out = await client.lookup("Skelost", "Game Boy Color", None)
    assert calls[0] == "Skelost GBC" and out.status is Status.FOUND


async def test_pico8_skipped():
    s, calls = fake({})
    out = await HltbClient(search=s, backoff=0).lookup("Celeste", "Pico 8", None)
    assert out.status is Status.SKIPPED and calls == []


async def test_library_case_sensitive_score_is_recomputed():
    # live case: the library scores "ARMORED CORE VI FIRES OF RUBICON" low because it compares case-sensitively
    s, _ = fake({"ARMORED CORE VI FIRES OF RUBICON": [[Entry("Armored Core VI: Fires of Rubicon", sim=0.1)]]})
    out = await HltbClient(search=s, backoff=0).lookup("ARMORED CORE VI FIRES OF RUBICON", "Xbox Series", None)
    assert out.status is Status.FOUND and out.candidate.similarity == 1.0


def test_default_search_keeps_low_library_scores(monkeypatch):
    import howlongtobeatpy
    seen = {}

    class FakeH:
        def __init__(self, input_minimum_similarity=0.4, **kw):
            seen["min"] = input_minimum_similarity

        async def async_search(self, q):
            return []
    monkeypatch.setattr(howlongtobeatpy, "HowLongToBeat", FakeH)
    HltbClient()
    assert seen["min"] == 0.0


async def test_breaker_stops_calling_after_consecutive_errors():
    # live case: HLTB blocks the IP for a few minutes after a burst; hammering it just extends the block
    s, calls = fake({})
    async def failing(q):
        calls.append(q)
        return None
    client = HltbClient(search=failing, backoff=0, retries=1, max_consecutive_errors=2, concurrency=1)
    outs = [await client.lookup(g, "SNES", None) for g in ["A", "B", "C", "D"]]
    assert [o.status for o in outs] == [Status.ERROR] * 4
    assert calls == ["A", "B"] and client.tripped


async def test_success_resets_breaker():
    seq = iter([None, [Entry("B")], None, [Entry("D")]])
    async def flaky(q):
        return next(seq)
    client = HltbClient(search=flaky, backoff=0, retries=1, max_consecutive_errors=2, concurrency=1)
    outs = [await client.lookup(g, "SNES", None) for g in ["A", "B", "C", "D"]]
    assert [o.status for o in outs] == [Status.ERROR, Status.FOUND, Status.ERROR, Status.FOUND]
    assert not client.tripped


def test_defaults_are_gentle():
    c = HltbClient(search=lambda q: None)
    assert (c._semaphore._value, c._retries, c._backoff, c._max_errors) == (2, 3, 5.0, 5)


async def test_alias_list_entry_scores_alone():   # live case: HLTB keeps alternative names as "A, B"
    e = Entry("The Walking Dead - A Telltale Games Series")
    e.game_alias = "The Walking Dead: The Complete First Season, The Walking Dead: Season 1"
    s, _ = fake({"The Walking Dead: Season 1": [[e]]})
    out = await HltbClient(search=s, backoff=0).lookup("The Walking Dead: Season 1", "PC", None)
    assert out.status is Status.FOUND and out.candidate.similarity == 1.0


async def test_unique_subtitled_title_is_accepted():   # live case: "Landstalker" -> "Landstalker: The Treasures of King Nole"
    s, _ = fake({"Landstalker": [[Entry("Landstalker: The Treasures of King Nole", sim=0.4), Entry("Land of Illusion", sim=0.5)]]})
    out = await HltbClient(search=s, backoff=0).lookup("Landstalker", "Mega Drive", None)
    assert out.status is Status.FOUND and out.candidate.name == "Landstalker: The Treasures of King Nole"


async def test_two_subtitled_titles_are_ambiguous():   # live case: "Dark Fall" has "The Journal" and "Lost Souls"
    s, _ = fake({"Dark Fall": [[Entry("Dark Fall: The Journal"), Entry("Dark Fall: Lost Souls")]]})
    out = await HltbClient(search=s, backoff=0).lookup("Dark Fall", "PC", None)
    assert out.status is Status.NOT_FOUND


async def test_hltb_platform_suffix_is_ignored():   # live case: "Sparkster" -> "Sparkster (SNES)", not the Genesis sequel
    s, _ = fake({"Sparkster": [[Entry("Sparkster (SNES)"), Entry("Sparkster: Rocket Knight Adventures 2")]]})
    out = await HltbClient(search=s, backoff=0).lookup("Sparkster", "SNES", None)
    assert out.candidate.name == "Sparkster (SNES)"


async def test_alias_key_ignores_case_and_spaces():   # live case: sheet name had a trailing space
    s, calls = fake({"Ultima: Runes of Virtue": [[Entry("Ultima: Runes of Virtue")]]})
    client = HltbClient(search=s, backoff=0, aliases={"ultima runes of virtues |game boy": "Ultima: Runes of Virtue"})
    out = await client.lookup("Ultima Runes of Virtues", "Game Boy", None)
    assert out.status is Status.FOUND and calls[0] == "Ultima: Runes of Virtue"
