from datetime import timedelta

import pytest

from card_collection_mcp.catalog import Ambiguous, NotFound, TcgError

YGO, POKEMON = 2, 3
PHNI, OBF = 23321, 23228


def test_games_resolve_by_name_nickname_or_id(catalog):
    assert catalog.game("Yu-Gi-Oh!")["category_id"] == YGO
    assert catalog.game("ygo")["category_id"] == YGO
    # 'Pokemon' is exact for Pokemon, so 'Pokemon Japan' doesn't make it ambiguous.
    assert catalog.game("Pokémon")["category_id"] == POKEMON
    assert catalog.game("mtg")["category_id"] == 1
    assert catalog.game("lorcana")["category_id"] == 71
    assert catalog.game(2)["category_id"] == YGO
    with pytest.raises(NotFound):
        catalog.game("Neopets")


def test_game_list_is_fetched_once_per_tcgcsv_update(catalog, fake):
    catalog.game("ygo")
    catalog.game("pokemon")
    assert fake.calls.count("tcgplayer/categories") == 1
    assert fake.calls.count("last-updated.txt") == 1


def test_sets_resolve_by_code_name_number_or_id(catalog):
    assert catalog.resolve_set(YGO, "PHNI")["group_id"] == PHNI
    assert catalog.resolve_set(YGO, "phantom nightmare")["group_id"] == PHNI
    assert catalog.resolve_set(YGO, "PHNI-EN008")["group_id"] == PHNI
    assert catalog.resolve_set(YGO, "Phantom Nitemare")["group_id"] == PHNI
    assert catalog.resolve_set(YGO, str(PHNI))["group_id"] == PHNI
    assert catalog.resolve_set(POKEMON, "obsidian flames")["group_id"] == OBF


def test_ambiguous_set_lists_the_candidates(catalog):
    with pytest.raises(Ambiguous) as err:
        catalog.resolve_set(YGO, "Phantom")
    assert "Phantom Nightmare [PHNI]" in str(err.value)
    assert "Phantom Darkness [PTDN]" in str(err.value)


def test_cards_are_pulled_once_and_prices_follow_tcgcsv_updates(catalog, fake, clock):
    catalog.ensure_set(catalog.resolve_set(YGO, "PHNI"))
    catalog.ensure_set(catalog.get_set(PHNI))
    assert fake.calls.count(f"tcgplayer/2/{PHNI}/products") == 1
    assert fake.calls.count(f"tcgplayer/2/{PHNI}/prices") == 1

    fake.overrides["last-updated.txt"] = b"2026-09-26T20:04:00+0000"
    clock.now += timedelta(days=1)
    catalog.ensure_set(catalog.get_set(PHNI))
    assert fake.calls.count(f"tcgplayer/2/{PHNI}/prices") == 2
    assert fake.calls.count(f"tcgplayer/2/{PHNI}/products") == 1
    days = [r[0] for r in catalog.conn.execute("SELECT DISTINCT day FROM price_history")]
    assert sorted(days) == ["2026-09-25", "2026-09-26"]


def test_sealed_product_is_not_a_card(catalog):
    catalog.ensure_set(catalog.resolve_set(YGO, "PHNI"))
    cards = catalog.cards_in_set(PHNI)
    assert len(cards) == 10
    assert all("Booster" not in c["name"] for c in cards)
    assert cards[0]["number"] == "PHNI-EN000"


def test_find_cards_by_name_or_number(catalog):
    phni = catalog.resolve_set(YGO, "PHNI")
    goblins = [536361, 536362]  # Ultra Rare and its Quarter Century Secret Rare twin
    assert [c["product_id"] for c in catalog.find_cards(YGO, "goblin biker", phni)] == goblins
    assert [c["product_id"] for c in catalog.find_cards(YGO, "8", phni)] == goblins
    # A full number names its own set, so no set is needed.
    assert [c["product_id"] for c in catalog.find_cards(YGO, "PHNI-EN008")] == goblins


def test_find_cards_without_a_set_searches_cached_sets_only(catalog):
    assert catalog.find_cards(YGO, "Junk Dragonlet") == []
    catalog.ensure_cards(catalog.resolve_set(YGO, "PHNI"))
    assert catalog.find_cards(YGO, "Junk Dragonlet")[0]["product_id"] == 536476
    assert catalog.coverage(YGO) == (1, 5)


def test_offline_falls_back_to_the_cache(catalog, fake, clock):
    catalog.ensure_set(catalog.resolve_set(YGO, "PHNI"))
    fake.offline = True
    clock.now += timedelta(days=1)
    catalog.ensure_set(catalog.get_set(PHNI))
    assert any("unreachable" in w for w in catalog.take_warnings())


def test_offline_with_nothing_cached_is_an_error(catalog, fake):
    fake.offline = True
    with pytest.raises(TcgError, match="list of games"):
        catalog.game("ygo")


def test_sync_game_caches_every_set(catalog, fake):
    for group in (23656, 23539, 258, 206):
        fake.overrides[f"tcgplayer/2/{group}/products"] = b'{"success": true, "results": []}'
    result = catalog.sync_game(YGO, budget_seconds=None)
    assert result == {"sets_cached": 5, "sets_total": 5, "pulled_now": 5, "remaining": 0}
    assert catalog.sync_game(YGO)["pulled_now"] == 0


def test_sync_game_stops_at_the_first_tcgcsv_error(catalog):
    # Only Phantom Nightmare has products in the fixtures; the newest set 404s.
    result = catalog.sync_game(YGO, budget_seconds=None)
    assert result["pulled_now"] == 0
    assert any("stopped early" in w for w in catalog.take_warnings())
