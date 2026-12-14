"""A Catalog over a temp database, fed by real tcgcsv responses recorded in fixtures/.

The fixtures are small slices of what tcgcsv served on 2026-09-25: the game
list, a few Yu-Gi-Oh! sets with Phantom Nightmare's cards and prices (including
Quarter Century Secret Rare twins that share a card number), and Pokemon's
Obsidian Flames (Normal / Reverse Holofoil / Holofoil printings).
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from card_collection_mcp import db
from card_collection_mcp.catalog import Catalog
from card_collection_mcp.tcgcsv import BASE_URL, TcgCsv, TcgCsvError

FIXTURES = Path(__file__).parent / "fixtures"

YGO, POKEMON = 2, 3
PHNI, OBF = 23321, 23228


class FakeTcgCsv:
    """Serves fixtures by URL and records every path asked for."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.offline = False
        self.overrides: dict[str, bytes] = {}

    def __call__(self, url: str) -> bytes:
        path = url.removeprefix(BASE_URL + "/")
        self.calls.append(path)
        if self.offline:
            raise TcgCsvError(f"could not reach {url}: offline")
        if path in self.overrides:
            return self.overrides[path]
        parts = path.split("/")
        if path == "last-updated.txt":
            name = path
        elif parts == ["tcgplayer", "categories"]:
            name = "categories.json"
        elif len(parts) == 3 and parts[2] == "groups":
            name = f"groups_{parts[1]}.json"
        elif len(parts) == 4:
            name = f"{parts[3]}_{parts[1]}_{parts[2]}.json"
        else:
            name = ""
        file = FIXTURES / name
        if not name or not file.exists():
            raise TcgCsvError(f"HTTP 404 from {url}")
        return file.read_bytes()


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def fake() -> FakeTcgCsv:
    return FakeTcgCsv()


@pytest.fixture
def clock() -> Clock:
    # An hour after the fixtures' tcgcsv update (2026-09-25T20:05:42Z).
    return Clock(datetime(2026, 9, 25, 21, 0, tzinfo=UTC))


@pytest.fixture
def catalog(tmp_path, fake, clock):
    conn = db.connect(tmp_path / "tcg.db")
    yield Catalog(conn, TcgCsv(fetch=fake, min_interval=0), now=clock)
    conn.close()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
