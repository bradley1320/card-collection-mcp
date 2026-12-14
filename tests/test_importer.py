"""Imports from a TCGplayer collection page, its table pasted as text, and CSVs.

The page and paste fixtures copy the real shapes seen on 2026-09-25. The TCGplayer
app's CSV columns are user-configurable and undocumented, so its fixture uses the
column names TCGplayer's help pages mention; CSV matching is by header name."""

import shutil
from pathlib import Path

import pytest

from card_collection_mcp import collection as col
from card_collection_mcp import importer
from card_collection_mcp.catalog import TcgError

FIXTURES = Path(__file__).parent / "fixtures"
APP_CSV = FIXTURES / "collection_app_style.csv"
PAGE = FIXTURES / "collection_page.html"
PASTED = FIXTURES / "collection_pasted.txt"


def quantities(catalog) -> dict:
    return {
        (r["product_id"], r["condition"], r["source"]): r["quantity"]
        for r in catalog.conn.execute("SELECT * FROM collection")
    }


def test_app_style_csv_imports_and_reports_what_did_not_match(catalog):
    out = importer.import_collection(catalog, APP_CSV, game="Yu-Gi-Oh!")
    assert (out["rows"], out["rows_matched"], out["unmatched_count"]) == (4, 3, 1)
    assert out["unmatched"][0]["line"] == 5
    assert quantities(catalog) == {
        # Rarity picks the Quarter Century Secret Rare out of the two PHNI-EN008 cards.
        (536362, "Near Mint", "tcgplayer"): 2,
        # The app writes the printing into the condition; only the condition is kept.
        (536476, "Lightly Played", "tcgplayer"): 1,
        # Matched by product id alone, with no card number given.
        (536354, "Near Mint", "tcgplayer"): 1,
    }


def test_dry_run_writes_nothing(catalog):
    out = importer.import_collection(catalog, APP_CSV, game="ygo", dry_run=True)
    assert out["copies"] == 4
    assert quantities(catalog) == {}


def test_reimport_with_replace_swaps_that_list_only(catalog):
    catalog.ensure_set(catalog.resolve_set(2, "PHNI"))
    col.add_cards(catalog, [{"product_id": 536361}])
    importer.import_collection(catalog, APP_CSV, game="ygo")
    out = importer.import_collection(catalog, APP_CSV, game="ygo", replace=True)
    assert out["replaced_entries"] == 3
    assert Path(out["backup"]).exists()
    held = quantities(catalog)
    assert held[(536362, "Near Mint", "tcgplayer")] == 2  # not doubled
    assert held[(536361, "Near Mint", "manual")] == 1  # hand-added card untouched


def test_product_line_column_allows_mixed_games(catalog, tmp_path):
    path = tmp_path / "mixed.csv"
    path.write_text(
        "Product Line,Set Name,Product Name,Number,Rarity,Condition,Quantity\n"
        "YuGiOh,Phantom Nightmare,Snake-Eyes Poplar (Quarter Century Secret Rare),"
        "PHNI-EN012,Quarter Century Secret Rare,Near Mint,1\n"
        "Pokemon,SV03: Obsidian Flames,Charizard ex - 125/197,125/197,Double Rare,NM,1\n",
        encoding="utf-8",
    )
    out = importer.import_collection(catalog, path)
    assert out["unmatched"] == []
    assert set(quantities(catalog)) == {
        (536367, "Near Mint", "tcgplayer"),
        (509879, "Near Mint", "tcgplayer"),
    }


def test_missing_columns_are_named(catalog, tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("Quantity,Notes\n1,hello\n", encoding="utf-8")
    with pytest.raises(TcgError, match="no card name column"):
        importer.import_collection(catalog, path, game="ygo")


def test_export_reads_back_in(catalog, tmp_path):
    importer.import_collection(catalog, APP_CSV, game="ygo")
    before = quantities(catalog)
    out = importer.export_csv(catalog, tmp_path / "backup.csv")
    assert (out["entries"], out["copies"]) == (3, 4)
    shutil.copy(tmp_path / "backup.csv", tmp_path / "again.csv")
    with catalog.conn:
        catalog.conn.execute("DELETE FROM collection")
    # No game given: the export carries its own Game column.
    importer.import_collection(catalog, tmp_path / "again.csv")
    assert quantities(catalog) == before


def held(catalog) -> dict:
    return {
        (r["product_id"], r["printing"]): r["quantity"]
        for r in catalog.conn.execute("SELECT * FROM collection")
    }


def test_collection_page_matches_by_product_id(catalog):
    out = importer.import_collection(catalog, PAGE)
    assert out["format"] == "tcgplayer collection page"
    assert (out["rows"], out["rows_matched"], out["copies"]) == (4, 4, 5)
    assert held(catalog) == {
        (536362, "1st Edition"): 2,
        (536476, "1st Edition"): 1,
        (536417, "1st Edition"): 1,  # the ' - Nue' in its name isn't mistaken for a printing
        (536354, "Limited"): 1,  # kept as TCGplayer says, though tcgcsv prices only 1st Edition
    }
    assert any("Limited has no TCGplayer price" in note for note in out["notes"])


def test_collection_link_is_fetched_and_read(catalog, monkeypatch):
    asked = []

    def fetch(url: str) -> str:
        asked.append(url)
        return PAGE.read_text(encoding="utf-8")

    monkeypatch.setattr(importer, "fetch_collection_page", fetch)
    link = "https://store.tcgplayer.com/collection/view/1234567"
    out = importer.import_collection(catalog, url=link, dry_run=True)
    assert asked == [link]
    assert (out["from"], out["rows_matched"]) == (link, 4)


def test_only_tcgplayer_collection_links_are_fetched(catalog):
    for link in ("https://example.com/collection/view/1", "https://www.tcgplayer.com/product/5"):
        with pytest.raises(TcgError, match="isn't a TCGplayer collection link"):
            importer.import_collection(catalog, url=link)


def test_pasted_table_rows_spread_over_several_lines(catalog):
    out = importer.import_collection(
        catalog, text=PASTED.read_text(encoding="utf-8"), game="Yu-Gi-Oh!"
    )
    assert out["format"] == "tcgplayer collection table (pasted)"
    assert (out["rows"], out["rows_matched"], out["copies"]) == (3, 2, 3)
    assert held(catalog) == {(536362, "1st Edition"): 2, (536417, "1st Edition"): 1}
    # Have 0 / Want 1 is reported, not imported.
    assert out["marked_want"]["cards"] == [
        {
            "name": "Snake-Eyes Poplar (Quarter Century Secret Rare)",
            "set": "Phantom Nightmare",
            "want": 1,
        }
    ]


def test_pasted_table_on_tab_separated_lines():
    text = (
        "Have\tWant\tTrade\tName\tSet\tLow\tMid\tHigh\n"
        "3\t0\t1\tOpen Image Preview Junk Dragonlet - [1st Edition]\tPhantom Nightmare\t$0.01\n"
    )
    assert importer.parse_pasted_table(text) == [
        {
            "line": "2",
            "quantity": "3",
            "want": "0",
            "name": "Junk Dragonlet",
            "printing": "1st Edition",
            "set": "Phantom Nightmare",
        }
    ]
