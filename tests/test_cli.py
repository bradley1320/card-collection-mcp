import json
from pathlib import Path

import pytest

from card_collection_mcp import catalog as catalog_module
from card_collection_mcp.cli import main
from card_collection_mcp.tcgcsv import TcgCsv

APP_CSV = Path(__file__).parent / "fixtures" / "collection_app_style.csv"


@pytest.fixture(autouse=True)
def offline_tcgcsv(monkeypatch, fake):
    monkeypatch.setattr(catalog_module, "TcgCsv", lambda: TcgCsv(fetch=fake, min_interval=0))


def test_import_then_export(tmp_path, capsys):
    db = str(tmp_path / "cli.db")
    assert main(["--db", db, "import", str(APP_CSV), "--game", "ygo"]) == 0
    assert json.loads(capsys.readouterr().out)["rows_matched"] == 3

    out = tmp_path / "out.csv"
    assert main(["--db", db, "export", str(out)]) == 0
    assert out.read_text(encoding="utf-8-sig").startswith("Game,Set,Set Code,Card Number")


def test_refresh_covers_the_sets_you_own(tmp_path, capsys):
    db = str(tmp_path / "cli.db")
    main(["--db", db, "import", str(APP_CSV), "--game", "ygo"])
    capsys.readouterr()
    assert main(["--db", db, "refresh"]) == 0
    assert json.loads(capsys.readouterr().out) == {"sets": 1, "still_stale": 0}


def test_a_bad_game_fails_with_a_message(tmp_path, capsys):
    assert main(["--db", str(tmp_path / "cli.db"), "sync", "neopets"]) == 1
    assert "no game called" in capsys.readouterr().err


def test_no_command_prints_help(capsys):
    assert main([]) == 0
    assert "serve" in capsys.readouterr().out


def test_import_takes_a_collection_link(tmp_path, capsys, monkeypatch):
    from card_collection_mcp import importer

    page = Path(__file__).parent / "fixtures" / "collection_page.html"
    monkeypatch.setattr(importer, "fetch_collection_page", lambda url: page.read_text("utf-8"))
    link = "https://store.tcgplayer.com/collection/view/1"
    assert main(["--db", str(tmp_path / "cli.db"), "import", link, "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["rows_matched"] == 4
