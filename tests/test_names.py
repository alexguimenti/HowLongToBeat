from enricher.names import clean_name, search_variants


def test_clean_strips_marks_and_curly_quotes():
    assert clean_name("Yoshi’s Crafted World™ ") == "Yoshi's Crafted World"
    assert clean_name("CATAN® - Console Edition") == "CATAN - Console Edition"
    assert clean_name("Super  Mario   Odyssey") == "Super Mario Odyssey"


def test_variants_drop_edition_suffix_and_parentheses():
    assert search_variants("Cult of the Lamb: Cultist Edition") == ["Cult of the Lamb: Cultist Edition", "Cult of the Lamb"]
    assert search_variants("Sea of Stars - Sunset Edition") == ["Sea of Stars - Sunset Edition", "Sea of Stars"]
    assert search_variants("Tetris (Rev A)") == ["Tetris (Rev A)", "Tetris"]


def test_variants_keep_plain_names_single():
    assert search_variants("Hollow Knight") == ["Hollow Knight"]
    # "Definitive Edition" is part of HLTB's own title, so the full name must come first
    assert search_variants("Hyrule Warriors: Definitive Edition")[0] == "Hyrule Warriors: Definitive Edition"


def test_similarity_ignores_case_and_punctuation():
    from enricher.names import similarity
    assert similarity("ARMORED CORE VI FIRES OF RUBICON", "Armored Core VI: Fires of Rubicon") == 1.0
    assert similarity("DAVE THE DIVER", "Dave the Diver") == 1.0
    assert similarity("Ace Ventura", "Ace Ventura: The CD-Rom Game") < 0.85


def test_similarity_keeps_plus_sign():  # live case: "Afterbirth" matched "Afterbirth+"
    from enricher.names import similarity
    assert similarity("The Binding of Isaac: Afterbirth", "The Binding of Isaac: Afterbirth+") < 1.0
    assert similarity("The Binding of Isaac: Afterbirth+", "The Binding of Isaac: Afterbirth+") == 1.0


def test_similarity_ignores_accents():   # live case: "Pokemon Yellow" vs HLTB "Pokémon Yellow"
    from enricher.names import similarity
    assert similarity("Pokemon Yellow", "Pokémon Yellow") == 1.0
