from enricher.matching import Candidate, pick_best


def c(**kw):
    base = dict(name="Game", game_id=1, year=2000, main_story=1.0, review_score=50,
                platforms=[], similarity=1.0, main_count=0)
    base.update(kw)
    return Candidate(**base)


def test_tie_broken_by_platform():  # live case: "Resident Evil 4" returns 2023 remake and 2005 original, both sim 1.0
    remake = c(name="Resident Evil 4", year=2023, platforms=["PC", "Xbox Series X/S"], similarity=1.0)
    orig = c(name="Resident Evil 4", year=2005, platforms=["PlayStation 2", "Nintendo GameCube"], similarity=1.0)
    assert pick_best([remake, orig], "PS2", None) is orig
    assert pick_best([remake, orig], "Xbox Series", None) is remake


def test_below_threshold_is_none():
    assert pick_best([c(similarity=0.74)], "Switch", None) is None


def test_year_breaks_remaining_tie():
    a, b = c(year=1991, similarity=1.0), c(year=2019, similarity=1.0)
    assert pick_best([b, a], "Unknown", 1990) is a


def test_unmapped_platform_falls_back_to_similarity():
    a, b = c(similarity=0.9), c(similarity=0.95)
    assert pick_best([a, b], "Other", None) is b


def test_from_entry_reads_library_fields():
    class E:
        game_name, game_id, release_world, main_story = "Zoop", 11597, 1995, 0.8
        review_score, profile_platforms, similarity = 42, ["Super Nintendo"], 1.0
        json_content = {"comp_main_count": 7}
    got = Candidate.from_entry(E())
    assert (got.name, got.game_id, got.year, got.main_count, got.platforms) == ("Zoop", 11597, 1995, 7, ["Super Nintendo"])


def test_exact_title_beats_sequel_on_right_platform():
    # review finding: platform must only break similarity ties, not outrank an exact title
    exact = c(name="Mega Man X", platforms=["Super Nintendo"], similarity=1.0)
    sequel = c(name="Mega Man X3", platforms=["Super Nintendo", "PlayStation"], similarity=0.95)
    assert pick_best([sequel, exact], "PS1", None) is exact


def test_steam_rows_prefer_pc_release():
    console = c(name="Gun", year=2005, platforms=["PlayStation 2", "Xbox"], main_count=50)
    pc = c(name="Gun", year=2006, platforms=["PC"], main_count=5)
    assert pick_best([console, pc], "Steam", None) is pc


def test_from_entry_reads_other_times():
    class E:
        game_name, game_id, release_world, main_story, main_extra, all_styles = "G", 1, 2000, 0, 9.5, 8.0
        review_score, profile_platforms, similarity, json_content = 0, [], 1.0, {}
    cand = Candidate.from_entry(E())
    assert (cand.main_extra, cand.all_styles) == (9.5, 8.0)
