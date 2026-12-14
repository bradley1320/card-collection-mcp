from card_collection_mcp.text import (
    base_name,
    fold,
    looks_like_number,
    number_matches,
    number_sort_key,
    words,
    ygo_set_code,
)


def test_fold_drops_case_accents_and_punctuation():
    assert fold("Pokémon") == "pokemon"
    assert fold("Yu-Gi-Oh!") == "yugioh"
    assert fold("SV03: Obsidian Flames") == "sv03obsidianflames"


def test_words_split_on_punctuation():
    assert words("Snake-Eyes Poplar") == ["snake", "eyes", "poplar"]


def test_base_name_strips_only_tcgplayer_suffixes():
    assert (
        base_name("Goblin Biker Dugg Charger (Quarter Century Secret Rare)")
        == "Goblin Biker Dugg Charger"
    )
    assert base_name("Charizard ex - 125/197") == "Charizard ex"
    # A hyphen that is part of the card's real name stays.
    assert base_name("Majespecter Orthrus - Nue") == "Majespecter Orthrus - Nue"


def test_ygo_set_code_comes_from_a_full_number():
    assert ygo_set_code("PHNI-EN008") == "PHNI"
    assert ygo_set_code("ra03-en123") == "RA03"
    assert ygo_set_code("Phantom Nightmare") is None


def test_numbers_are_told_apart_from_names():
    for text in ("PHNI-EN008", "EN008", "125/197", "84", "TG05/TG30"):
        assert looks_like_number(text), text
    for text in ("Sangan", "Number 39: Utopia", "Blue-Eyes White Dragon", ""):
        assert not looks_like_number(text), text


def test_number_matches_the_short_forms_people_say():
    assert number_matches("PHNI-EN008", "PHNI-EN008")
    assert number_matches("en008", "PHNI-EN008")
    assert number_matches("8", "PHNI-EN008")
    assert number_matches("125", "125/197")
    assert number_matches("84", "084")
    assert number_matches("TG05", "TG05/TG30")


def test_number_does_not_match_a_different_card():
    assert not number_matches("9", "PHNI-EN008")
    assert not number_matches("RA03-EN008", "PHNI-EN008")
    # Letters before a Pokémon number are part of it.
    assert not number_matches("5", "TG05/TG30")
    assert not number_matches("8", None)


def test_number_sort_key_is_natural():
    assert sorted(["PHNI-EN010", "PHNI-EN009", "PHNI-EN100"], key=number_sort_key) == [
        "PHNI-EN009",
        "PHNI-EN010",
        "PHNI-EN100",
    ]
    assert sorted(["100/197", "TG01/TG30", "99/197"], key=number_sort_key) == [
        "99/197",
        "100/197",
        "TG01/TG30",
    ]
