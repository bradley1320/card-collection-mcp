from urllib.parse import parse_qs, urlparse

from card_collection_mcp.massentry import MAX_URL_LENGTH, entry_line, links, shopping_list


def test_lines_use_the_format_tcgplayer_accepted():
    # Exactly the line that put the Quarter Century Secret Rare in a cart on 2026-09-25.
    assert (
        entry_line(
            1, "Goblin Biker Dugg Charger (Quarter Century Secret Rare)", "PHNI", "PHNI-EN008"
        )
        == "1 Goblin Biker Dugg Charger (Quarter Century Secret Rare) [PHNI] PHNI-EN008"
    )
    # Non Yu-Gi-Oh! numbers are left off; TCGplayer's product name already pins the card.
    assert (
        entry_line(2, "Charizard ex - 125/197", "OBF", "125/197")
        == "2 Charizard ex - 125/197 [OBF]"
    )


def test_link_prefills_mass_entry():
    (url,) = links(
        "YuGiOh", ["1 Junk Dragonlet [PHNI] PHNI-EN099", "2 Spirit of Yubel [PHNI] PHNI-EN001"]
    )
    assert url == (
        "https://www.tcgplayer.com/massentry?productline=YuGiOh&c=1+Junk+Dragonlet+%5BPHNI%5D"
        "+PHNI-EN099%7C%7C2+Spirit+of+Yubel+%5BPHNI%5D+PHNI-EN001"
    )


def test_long_lists_are_split_without_losing_lines():
    lines = [f"1 Some Card Number {i} [PHNI] PHNI-EN{i:03d}" for i in range(400)]
    urls = links("YuGiOh", lines)
    assert len(urls) > 1
    assert all(len(u) <= MAX_URL_LENGTH for u in urls)
    recovered = [x for u in urls for x in parse_qs(urlparse(u).query)["c"][0].split("||")]
    assert recovered == lines


def test_cards_from_sets_without_a_code_are_bought_one_by_one():
    out = shopping_list(
        "YuGiOh",
        [
            {"name": "A", "set_code": None, "number": "X-1", "url": "u", "market": 1.0, "low": 0.5},
            {
                "name": "B",
                "set_code": "PHNI",
                "number": "PHNI-EN001",
                "url": "v",
                "market": 2.0,
                "low": 1.0,
            },
        ],
    )
    assert out["buy_individually"] == [{"name": "A", "url": "u"}]
    assert out["mass_entry_text"] == "1 B [PHNI] PHNI-EN001"
    assert out["estimated_total"] == {"market": 3.0, "cheapest_listings": 1.5}
