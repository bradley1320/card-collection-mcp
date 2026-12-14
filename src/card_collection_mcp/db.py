"""The SQLite file: TCGplayer catalog cache, price history and your collection.

One file on purpose, so a single copy is a complete backup. Catalog rows are
only ever upserted, never deleted: a collection row has to keep resolving to
its card even if TCGplayer later drops or merges the product.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE categories (
    category_id   INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    display_name  TEXT
);

-- TCGplayer calls a set a "group". products_modified_on remembers which
-- modified_on the cached card list was pulled at, so a changed set is re-pulled.
CREATE TABLE groups (
    group_id              INTEGER PRIMARY KEY,
    category_id           INTEGER NOT NULL,
    name                  TEXT NOT NULL,
    code                  TEXT,
    published_on          TEXT,
    modified_on           TEXT,
    products_synced_at    TEXT,
    products_modified_on  TEXT,
    prices_as_of          TEXT
);
CREATE INDEX groups_by_category ON groups (category_id);

-- number is NULL for sealed product (boxes, packs), which is how cards are told apart.
CREATE TABLE products (
    product_id   INTEGER PRIMARY KEY,
    group_id     INTEGER NOT NULL,
    category_id  INTEGER NOT NULL,
    name         TEXT NOT NULL,
    number       TEXT,
    rarity       TEXT,
    url          TEXT,
    image_url    TEXT
);
CREATE INDEX products_by_group ON products (group_id);
CREATE INDEX products_by_category ON products (category_id);

-- Latest price per printing (tcgcsv's subTypeName: 1st Edition, Holofoil, ...).
CREATE TABLE prices (
    product_id  INTEGER NOT NULL,
    printing    TEXT NOT NULL,
    low         REAL,
    mid         REAL,
    high        REAL,
    market      REAL,
    direct_low  REAL,
    as_of       TEXT NOT NULL,
    PRIMARY KEY (product_id, printing)
);

-- One row per day a set's prices were pulled; tcgcsv keeps no history of its own
-- that is cheap to read, so this is what "cheapest in 30 days" is measured against.
CREATE TABLE price_history (
    product_id  INTEGER NOT NULL,
    printing    TEXT NOT NULL,
    day         TEXT NOT NULL,
    low         REAL,
    market      REAL,
    PRIMARY KEY (product_id, printing, day)
);

-- source separates hand-added cards ('manual') from each imported list, so
-- re-importing a fresh export replaces that list without touching the rest.
CREATE TABLE collection (
    product_id  INTEGER NOT NULL,
    printing    TEXT NOT NULL,
    condition   TEXT NOT NULL,
    source      TEXT NOT NULL,
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (product_id, printing, condition, source)
);

CREATE TABLE tracked_sets (
    group_id  INTEGER PRIMARY KEY,
    level     TEXT NOT NULL,
    added_at  TEXT NOT NULL
);

CREATE TABLE meta (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
"""


def default_path() -> Path:
    env = os.environ.get("CARD_COLLECTION_MCP_DB")
    return Path(env) if env else Path.home() / ".card-collection-mcp" / "tcg.db"


def connect(path: str | Path) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    # MCP runs synchronous tools on worker threads; the server serialises
    # access with a lock, so sharing one connection across threads is safe.
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    # WAL lets `card-collection-mcp refresh` write while Claude has the server open.
    conn.execute("PRAGMA journal_mode = WAL")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version > SCHEMA_VERSION:
        raise RuntimeError(f"{path} was written by a newer card-collection-mcp (schema {version})")
    return conn


def db_file(conn: sqlite3.Connection) -> Path | None:
    name = conn.execute("PRAGMA database_list").fetchone()["file"]
    return Path(name) if name else None


def backup(conn: sqlite3.Connection, keep: int = 5) -> Path | None:
    """Copy the whole database next to itself, keeping the newest `keep` copies."""
    source = db_file(conn)
    if source is None:  # in-memory database: nothing on disk to protect
        return None
    folder = source.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{source.stem}-{datetime.now():%Y%m%d-%H%M%S}.db"
    target = sqlite3.connect(dest)
    try:
        conn.backup(target)
    finally:
        target.close()
    for old in sorted(folder.glob(f"{source.stem}-*.db"))[:-keep]:
        old.unlink()
    return dest


def meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))
