"""The TCGplayer app's CSV columns are user-configurable and undocumented, so the
fixture uses the column names its help pages mention (Quantity, Name, Set, Card
Number, Printing, Condition, ...). Matching is by header name, not position."""

import shutil
from pathlib import Path

import pytest

from tcg_player import collection as col
from tcg_player import importer
from tcg_player.catalog import TcgError

FIXTURES = Path(__file__).parent / "fixtures"
APP_CSV = FIXTURES / "collection_app_style.csv"


def quantities(catalog) -> dict:
    return {
        (r["product_id"], r["condition"], r["source"]): r["quantity"]
        for r in catalog.conn.execute("SELECT * FROM collection")
    }


def test_app_style_csv_imports_and_reports_what_did_not_match(catalog):
    out = importer.import_csv(catalog, APP_CSV, game="Yu-Gi-Oh!")
    assert (out["rows"], out["rows_matched"], out["unmatched_count"]) == (4, 3, 1)
    assert out["unmatched"][0]["line"] == 5
    assert quantities(catalog) == {
        # Rarity picks the Quarter Century Secret Rare out of the two PHNI-EN008 cards.
        (536362, "Near Mint", "tcgplayer-app"): 2,
        # The app writes the printing into the condition; only the condition is kept.
        (536476, "Lightly Played", "tcgplayer-app"): 1,
        # Matched by product id alone, with no card number given.
        (536354, "Near Mint", "tcgplayer-app"): 1,
    }


def test_dry_run_writes_nothing(catalog):
    out = importer.import_csv(catalog, APP_CSV, game="ygo", dry_run=True)
    assert out["copies"] == 4
    assert quantities(catalog) == {}


def test_reimport_with_replace_swaps_that_list_only(catalog):
    catalog.ensure_set(catalog.resolve_set(2, "PHNI"))
    col.add_cards(catalog, [{"product_id": 536361}])
    importer.import_csv(catalog, APP_CSV, game="ygo")
    out = importer.import_csv(catalog, APP_CSV, game="ygo", replace=True)
    assert out["replaced_entries"] == 3
    assert Path(out["backup"]).exists()
    held = quantities(catalog)
    assert held[(536362, "Near Mint", "tcgplayer-app")] == 2  # not doubled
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
    out = importer.import_csv(catalog, path)
    assert out["unmatched"] == []
    assert set(quantities(catalog)) == {
        (536367, "Near Mint", "tcgplayer-app"),
        (509879, "Near Mint", "tcgplayer-app"),
    }


def test_missing_columns_are_named(catalog, tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("Quantity,Notes\n1,hello\n", encoding="utf-8")
    with pytest.raises(TcgError, match="no card name column"):
        importer.import_csv(catalog, path, game="ygo")


def test_export_reads_back_in(catalog, tmp_path):
    importer.import_csv(catalog, APP_CSV, game="ygo")
    before = quantities(catalog)
    out = importer.export_csv(catalog, tmp_path / "backup.csv")
    assert (out["entries"], out["copies"]) == (3, 4)
    shutil.copy(tmp_path / "backup.csv", tmp_path / "again.csv")
    with catalog.conn:
        catalog.conn.execute("DELETE FROM collection")
    importer.import_csv(catalog, tmp_path / "again.csv")  # the export carries its own Game column
    assert quantities(catalog) == before
