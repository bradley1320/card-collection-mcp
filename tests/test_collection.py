import pytest

from card_collection_mcp import collection as col
from card_collection_mcp.catalog import Ambiguous, NotFound, TcgError

YGO, POKEMON = 2, 3
PHNI, OBF = 23321, 23228


def phni(catalog):
    return catalog.ensure_set(catalog.resolve_set(YGO, "PHNI"))


def obf(catalog):
    return catalog.ensure_set(catalog.resolve_set(POKEMON, "OBF"))


def quantities(catalog) -> dict:
    return {
        (r["product_id"], r["printing"], r["condition"], r["source"]): r["quantity"]
        for r in catalog.conn.execute("SELECT * FROM collection")
    }


def test_conditions_accept_the_usual_shorthands():
    assert col.condition_name("nm") == "Near Mint"
    assert col.condition_name("") == "Near Mint"
    assert col.condition_name("Lightly Played 1st Edition") == "Lightly Played"
    with pytest.raises(TcgError):
        col.condition_name("mint-ish")


def test_adding_accumulates_and_fills_in_the_only_printing(catalog):
    phni(catalog)
    col.add_cards(catalog, [{"product_id": 536361, "quantity": 2, "condition": "nm"}])
    added = col.add_cards(catalog, [{"product_id": 536361}])["added"][0]
    assert added["printing"] == "1st Edition"
    assert added["you_now_own"] == 3


def test_adding_needs_a_card_from_the_catalog(catalog):
    with pytest.raises(NotFound, match="find_cards"):
        col.add_cards(catalog, [{"product_id": 999}])


def test_adding_is_all_or_nothing(catalog):
    phni(catalog)
    with pytest.raises(TcgError):
        col.add_cards(
            catalog,
            [{"product_id": 536361}, {"product_id": 536476, "condition": "mint-ish"}],
        )
    assert quantities(catalog) == {}


def test_a_card_with_several_printings_needs_one_named(catalog):
    obf(catalog)
    with pytest.raises(Ambiguous, match="Reverse Holofoil"):
        col.add_cards(catalog, [{"product_id": 509637}])  # Oddish
    added = col.add_cards(catalog, [{"product_id": 509637, "printing": "reverse holo"}])
    assert added["added"][0]["printing"] == "Reverse Holofoil"
    with pytest.raises(TcgError, match="comes as"):
        col.add_cards(catalog, [{"product_id": 509637, "printing": "sparkly"}])


def test_removing_asks_which_copy_when_it_matters(catalog):
    phni(catalog)
    col.add_cards(
        catalog,
        [{"product_id": 536361, "quantity": 2}, {"product_id": 536361, "condition": "LP"}],
    )
    with pytest.raises(Ambiguous, match="Lightly Played"):
        col.remove_cards(catalog, [{"product_id": 536361}])
    removed = col.remove_cards(
        catalog, [{"product_id": 536361, "condition": "Near Mint", "quantity": 2}]
    )
    assert removed["removed"][0]["you_now_own"] == 1
    with pytest.raises(TcgError, match="only have 1"):
        col.remove_cards(catalog, [{"product_id": 536361, "quantity": 5}])


def test_my_collection_values_sorts_and_filters(catalog):
    phni(catalog)
    col.add_cards(
        catalog, [{"product_id": 536362, "quantity": 2}, {"product_id": 536476, "quantity": 3}]
    )
    everything = col.my_collection(catalog)
    assert everything["summary"] == {
        "distinct_cards": 2,
        "copies": 5,
        "market_value": 29.37,  # 2 x 14.52 + 3 x 0.11
        "unpriced_entries": 0,
    }
    assert everything["cards"][0]["product_id"] == 536362
    assert [c["product_id"] for c in col.my_collection(catalog, query="junk")["cards"]] == [536476]
    by_number = col.my_collection(catalog, query="PHNI-EN008")["cards"]
    assert [c["product_id"] for c in by_number] == [536362]


def test_card_level_counts_each_number_once(catalog):
    s = phni(catalog)
    col.add_cards(catalog, [{"product_id": 536362}])  # the QCSR version of PHNI-EN008
    card = col.completion(catalog, s, "card")
    assert (card["owned"], card["total"]) == (1, 7)
    assert card["cost_to_complete"]["market"] == 69.9
    # A missing number is priced at its cheapest version: the Ultra Rare, not the QCSR.
    en012 = next(m for m in card["missing"] if m["number"] == "PHNI-EN012")
    assert (en012["product_id"], en012["market"]) == (536366, 2.68)


def test_rarity_level_wants_every_version(catalog):
    s = phni(catalog)
    col.add_cards(catalog, [{"product_id": 536362}])
    rarity = col.completion(catalog, s, "rarity")
    assert (rarity["owned"], rarity["total"]) == (1, 10)
    assert any(m["product_id"] == 536361 for m in rarity["missing"])
    qcsr = col.completion(catalog, s, "rarity", rarity=["quarter century secret rare"])
    assert (qcsr["owned"], qcsr["total"]) == (1, 4)


def test_master_level_wants_every_printing(catalog):
    s = obf(catalog)
    col.add_cards(catalog, [{"product_id": 509637, "printing": "Normal"}])
    master = col.completion(catalog, s, "master")
    assert (master["owned"], master["total"]) == (1, 7)
    assert any(
        m["product_id"] == 509637 and m["printing"] == "Reverse Holofoil" for m in master["missing"]
    )
    card = col.completion(catalog, s, "card")
    assert (card["owned"], card["total"]) == (1, 5)


def test_missing_cards_filter_by_price_and_sort_cheapest_first(catalog):
    cheap = col.completion(catalog, phni(catalog), "card", max_price=1.0, sort="price")
    assert [m["market"] for m in cheap["missing"]] == [0.11, 0.32, 0.53, 0.99]
    assert cheap["missing_under_max_price"] == 4
    assert cheap["cost_of_those"]["market"] == 1.95


def test_deals_are_listings_far_under_market(catalog):
    out = col.find_deals(catalog, [(phni(catalog), "card")], min_discount=0.9, min_saving=0)
    # Spirit of Yubel lists at 0.04 against 1.47; Junk Dragonlet at 0.01 against 0.11.
    assert [d["number"] for d in out["deals"]] == ["PHNI-EN001", "PHNI-EN099"]


# By percentage alone every bulk common is a deal: on the live Phantom Nightmare set that was
# 95 of 97 missing cards. By default a deal must also save at least 50 cents.
def test_deals_skip_bulk_cards_by_default(catalog):
    out = col.find_deals(catalog, [(phni(catalog), "card")], min_discount=0.9)
    # Junk Dragonlet's 0.01 against 0.11 saves a dime; Spirit of Yubel saves 1.43.
    assert [d["number"] for d in out["deals"]] == ["PHNI-EN001"]


def test_deals_include_prices_falling_against_their_own_history(catalog):
    s = phni(catalog)
    with catalog.conn:
        for day in ("2026-09-20", "2026-09-21", "2026-09-22"):
            catalog.conn.execute(
                "INSERT INTO price_history VALUES (536416, '1st Edition', ?, 0.05, 0.60)", (day,)
            )
    deals = col.find_deals(catalog, [(s, "card")], min_discount=0.99, min_saving=0)["deals"]
    assert [d["number"] for d in deals] == ["PHNI-EN050"]
    assert deals[0]["vs_30d_avg"] == -0.4  # 0.32 now against a 0.53 average


def test_tracked_sets_feed_the_overview(catalog):
    s = phni(catalog)
    col.track_set(catalog, s, "rarity")
    (summary,) = col.overview(catalog)["tracked_sets"]
    assert (summary["level"], summary["total"]) == ("rarity", 10)
    assert col.default_game(catalog)["category_id"] == YGO
    assert col.sets_in_use(catalog) == [PHNI]
    assert col.untrack_set(catalog, s)
    assert col.overview(catalog)["tracked_sets"] == []


def test_default_game_is_where_most_cards_are(catalog):
    assert col.default_game(catalog) is None
    phni(catalog)
    obf(catalog)
    col.add_cards(catalog, [{"product_id": 536476, "quantity": 3}])
    col.add_cards(catalog, [{"product_id": 509879}])
    assert col.default_game(catalog)["category_id"] == YGO


def test_a_real_printing_without_a_price_is_kept_and_flagged(catalog):
    phni(catalog)
    added = col.add_cards(catalog, [{"product_id": 536354, "printing": "Limited"}])["added"][0]
    assert added["printing"] == "Limited"
    assert "no TCGplayer price" in added["note"]
