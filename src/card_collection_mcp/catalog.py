"""TCGplayer's catalog, cached from tcgcsv.com into SQLite and fetched on demand.

Nothing is bulk-downloaded up front. A set's cards and prices are pulled the
first time something asks about that set, and again once tcgcsv publishes its
next daily update. `sync_game` exists only for searching every set by name.
"""

from __future__ import annotations

import difflib
import sqlite3
import time
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from card_collection_mcp.db import connect, default_path, meta_get, meta_set
from card_collection_mcp.tcgcsv import TcgCsv, TcgCsvError
from card_collection_mcp.text import (
    base_name,
    fold,
    looks_like_number,
    number_matches,
    number_sort_key,
    words,
    ygo_set_code,
)


class TcgError(Exception):
    """A failure the user (or Claude) can act on. Its message is shown as-is."""


class NotFound(TcgError):
    pass


class Ambiguous(TcgError):
    def __init__(self, what: str, candidates: Iterable[str]):
        shown = list(candidates)
        more = f" (+{len(shown) - 12} more)" if len(shown) > 12 else ""
        super().__init__(f"{what} matches several; say which: {'; '.join(shown[:12])}{more}")


# Folded spellings people use that TCGplayer's own category names don't cover.
GAME_ALIASES = {
    "mtg": 1,
    "magicthegathering": 1,
    "ygo": 2,
    "yugioh": 2,
    "yugiohtcg": 2,
    "ptcg": 3,
    "pokemontcg": 3,
}

STAMP_RECHECK = timedelta(hours=1)
# New sets keep gaining products for a while (presale lists, promos, alt rarities).
RECENT_SET = timedelta(days=90)

PRODUCT_SELECT = """
SELECT p.*, g.name AS set_name, g.code AS set_code, g.published_on
FROM products p JOIN groups g ON g.group_id = p.group_id
"""

UPSERT_GROUP = """
INSERT INTO groups (group_id, category_id, name, code, published_on, modified_on)
VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT (group_id) DO UPDATE SET
    category_id = excluded.category_id, name = excluded.name, code = excluded.code,
    published_on = excluded.published_on, modified_on = excluded.modified_on
"""

UPSERT_PRODUCT = """
INSERT INTO products (product_id, group_id, category_id, name, number, rarity, url, image_url)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (product_id) DO UPDATE SET
    group_id = excluded.group_id, category_id = excluded.category_id, name = excluded.name,
    number = excluded.number, rarity = excluded.rarity, url = excluded.url,
    image_url = excluded.image_url
"""


def utcnow() -> datetime:
    return datetime.now(UTC)


def _day(text: str | None) -> date | None:
    try:
        return date.fromisoformat(text[:10]) if text else None
    except ValueError:
        return None


def game_label(game: sqlite3.Row) -> str:
    return game["display_name"] or game["name"]


def set_label(s: sqlite3.Row) -> str:
    code = f" [{s['code']}]" if s["code"] else ""
    year = f", {s['published_on'][:4]}" if s["published_on"] else ""
    return f"{s['name']}{code} (id {s['group_id']}{year})"


def _product_row(p: dict, s: sqlite3.Row) -> tuple:
    ext = {e.get("name"): e.get("value") for e in p.get("extendedData") or []}
    return (
        p["productId"],
        s["group_id"],
        s["category_id"],
        p["name"],
        ext.get("Number") or None,
        ext.get("Rarity") or None,
        p.get("url"),
        p.get("imageUrl"),
    )


def _in(ids: list[int]) -> str:
    return ",".join("?" * len(ids))


class Catalog:
    def __init__(self, conn: sqlite3.Connection, api: TcgCsv, now: Callable[[], datetime] = utcnow):
        self.conn = conn
        self.api = api
        self.now = now
        self.warnings: list[str] = []

    # -- bookkeeping --------------------------------------------------------

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def take_warnings(self) -> list[str]:
        taken, self.warnings = self.warnings, []
        return taken

    def remote_stamp(self) -> str:
        """tcgcsv's last-updated stamp, re-checked at most hourly ('' if never reached).

        A failed check also counts as a check, so being offline costs one
        timeout an hour rather than one per tool call.
        """
        stamp = meta_get(self.conn, "remote_stamp") or ""
        checked = meta_get(self.conn, "remote_stamp_checked_at")
        if checked and self.now() - datetime.fromisoformat(checked) < STAMP_RECHECK:
            return stamp
        try:
            stamp = self.api.last_updated()
        except TcgCsvError as exc:
            self.warn(f"tcgcsv.com unreachable ({exc}); showing cached data")
        with self.conn:
            meta_set(self.conn, "remote_stamp", stamp)
            meta_set(self.conn, "remote_stamp_checked_at", self.now().isoformat())
        return stamp

    # -- games --------------------------------------------------------------

    def games(self) -> list[sqlite3.Row]:
        stamp = self.remote_stamp()
        have = self.conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
        if not have or meta_get(self.conn, "categories_stamp") != stamp:
            try:
                rows = self.api.categories()
            except TcgCsvError as exc:
                if not have:
                    raise TcgError(f"can't load TCGplayer's list of games: {exc}") from exc
                self.warn(f"couldn't refresh the list of games ({exc})")
            else:
                with self.conn:
                    self.conn.executemany(
                        "INSERT INTO categories (category_id, name, display_name) VALUES (?, ?, ?)"
                        " ON CONFLICT (category_id) DO UPDATE SET"
                        " name = excluded.name, display_name = excluded.display_name",
                        [(c["categoryId"], c["name"], c.get("displayName")) for c in rows],
                    )
                    meta_set(self.conn, "categories_stamp", stamp)
        return self.conn.execute("SELECT * FROM categories ORDER BY category_id").fetchall()

    def game(self, query: str | int) -> sqlite3.Row:
        """A game by id, TCGplayer name, display name or common nickname ('ygo', 'mtg')."""
        games = self.games()
        text = str(query).strip()
        q = fold(text)
        wanted_id = int(text) if text.isdigit() else GAME_ALIASES.get(q)
        if wanted_id is not None:
            for g in games:
                if g["category_id"] == wanted_id:
                    return g
            raise NotFound(f"no game with id {wanted_id}")

        def names(g: sqlite3.Row) -> set[str]:
            return {fold(g["name"]), fold(g["display_name"] or "")}

        exact = [g for g in games if q in names(g)]
        if len(exact) == 1:
            return exact[0]
        partial = [g for g in games if q and any(q in n for n in names(g))]
        if len(partial) == 1:
            return partial[0]
        if partial:
            raise Ambiguous(f"game {text!r}", [game_label(g) for g in partial])
        raise NotFound(f"no game called {text!r}; try Yu-Gi-Oh!, Pokemon, Magic or Lorcana")

    # -- sets ---------------------------------------------------------------

    def sets(self, category_id: int) -> list[sqlite3.Row]:
        """Every set in a game, newest first (future-dated presale sets included)."""
        stamp = self.remote_stamp()
        key = f"groups_stamp:{category_id}"
        have = self.conn.execute(
            "SELECT COUNT(*) FROM groups WHERE category_id = ?", (category_id,)
        ).fetchone()[0]
        if not have or meta_get(self.conn, key) != stamp:
            try:
                rows = self.api.groups(category_id)
            except TcgCsvError as exc:
                if not have:
                    raise TcgError(f"can't load the list of sets: {exc}") from exc
                self.warn(f"couldn't refresh the list of sets ({exc})")
            else:
                with self.conn:
                    self.conn.executemany(
                        UPSERT_GROUP,
                        [
                            (
                                g["groupId"],
                                category_id,
                                g["name"],
                                g.get("abbreviation") or None,
                                g.get("publishedOn"),
                                g.get("modifiedOn"),
                            )
                            for g in rows
                        ],
                    )
                    meta_set(self.conn, key, stamp)
        return self.conn.execute(
            "SELECT * FROM groups WHERE category_id = ? ORDER BY published_on DESC, group_id DESC",
            (category_id,),
        ).fetchall()

    def get_set(self, group_id: int) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM groups WHERE group_id = ?", (group_id,)).fetchone()
        if row is None:
            raise NotFound(f"no set with id {group_id}")
        return row

    def match_sets(self, category_id: int, query: str) -> list[sqlite3.Row]:
        """Sets matching `query`, best tier only: exact code or name, then name
        containment, then set id, then close spellings."""
        sets = self.sets(category_id)
        q = query.strip()
        fq = fold(q)
        code = fold(ygo_set_code(q) or q)
        exact = [
            s for s in sets if fold(s["name"]) == fq or (s["code"] and fold(s["code"]) == code)
        ]
        if exact:
            return exact
        qw = words(q)
        contains = [
            s
            for s in sets
            if fq and (fq in fold(s["name"]) or all(w in words(s["name"]) for w in qw))
        ]
        if contains:
            return contains
        if q.isdigit():
            by_id = [s for s in sets if s["group_id"] == int(q)]
            if by_id:
                return by_id
        folded: dict[str, sqlite3.Row] = {}
        for s in sets:
            folded.setdefault(fold(s["name"]), s)
        return [folded[c] for c in difflib.get_close_matches(fq, list(folded), n=8, cutoff=0.75)]

    def resolve_set(self, category_id: int, query: str) -> sqlite3.Row:
        matches = self.match_sets(category_id, query)
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise NotFound(f"no set matches {query!r}; find_sets lists them")
        raise Ambiguous(f"set {query!r}", [set_label(s) for s in matches])

    # -- cards --------------------------------------------------------------

    def _cards_stale(self, s: sqlite3.Row) -> bool:
        if s["products_modified_on"] != s["modified_on"]:
            return True
        synced = datetime.fromisoformat(s["products_synced_at"])
        published = _day(s["published_on"])
        recent = published is None or self.now().date() - published < RECENT_SET
        return self.now() - synced > (timedelta(days=1) if recent else timedelta(days=30))

    def _pull_cards(self, s: sqlite3.Row) -> None:
        rows = self.api.products(s["category_id"], s["group_id"])
        with self.conn:
            self.conn.executemany(UPSERT_PRODUCT, [_product_row(p, s) for p in rows])
            self.conn.execute(
                "UPDATE groups SET products_synced_at = ?, products_modified_on = ?"
                " WHERE group_id = ?",
                (self.now().isoformat(), s["modified_on"], s["group_id"]),
            )

    def ensure_cards(self, s: sqlite3.Row) -> None:
        if s["products_synced_at"] and not self._cards_stale(s):
            return
        try:
            self._pull_cards(s)
        except TcgCsvError as exc:
            if not s["products_synced_at"]:
                raise TcgError(f"can't load the cards in {s['name']}: {exc}") from exc
            self.warn(f"couldn't refresh {s['name']} ({exc}); using its cached card list")

    def ensure_prices(self, s: sqlite3.Row) -> None:
        stamp = self.remote_stamp()
        held = s["prices_as_of"]
        if held and (not stamp or held >= stamp):
            return
        try:
            rows = self.api.prices(s["category_id"], s["group_id"])
        except TcgCsvError as exc:
            if not held:
                raise TcgError(f"can't load prices for {s['name']}: {exc}") from exc
            self.warn(f"couldn't refresh {s['name']} prices ({exc}); they are from {held[:10]}")
            return
        stamp = stamp or self.now().strftime("%Y-%m-%dT%H:%M:%S+0000")
        rows = [r for r in rows if r.get("subTypeName")]
        with self.conn:
            self.conn.execute(
                "DELETE FROM prices WHERE product_id IN"
                " (SELECT product_id FROM products WHERE group_id = ?)",
                (s["group_id"],),
            )
            self.conn.executemany(
                "INSERT OR REPLACE INTO prices VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        r["productId"],
                        r["subTypeName"],
                        r.get("lowPrice"),
                        r.get("midPrice"),
                        r.get("highPrice"),
                        r.get("marketPrice"),
                        r.get("directLowPrice"),
                        stamp,
                    )
                    for r in rows
                ],
            )
            self.conn.executemany(
                "INSERT OR REPLACE INTO price_history VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        r["productId"],
                        r["subTypeName"],
                        stamp[:10],
                        r.get("lowPrice"),
                        r.get("marketPrice"),
                    )
                    for r in rows
                ],
            )
            self.conn.execute(
                "UPDATE groups SET prices_as_of = ? WHERE group_id = ?", (stamp, s["group_id"])
            )

    def ensure_set(self, s: sqlite3.Row) -> sqlite3.Row:
        """The set's cards and prices, fetched or refreshed as needed."""
        self.ensure_cards(s)
        self.ensure_prices(self.get_set(s["group_id"]))
        return self.get_set(s["group_id"])

    def refresh_prices(self, group_ids: Iterable[int], budget_seconds: float | None = None) -> int:
        """Bring these sets' prices up to date; returns how many were left stale
        when the time budget ran out."""
        stamp = self.remote_stamp()
        stale = [
            s
            for s in (self.get_set(g) for g in sorted(set(group_ids)))
            if not s["prices_as_of"] or (stamp and s["prices_as_of"] < stamp)
        ]
        start = time.monotonic()
        for i, s in enumerate(stale):
            if budget_seconds is not None and time.monotonic() - start > budget_seconds:
                left = len(stale) - i
                self.warn(
                    f"prices for {left} sets are from an earlier day;"
                    " `card-collection-mcp refresh` updates everything"
                )
                return left
            self.ensure_cards(s)
            self.ensure_prices(self.get_set(s["group_id"]))
        return 0

    def product(self, product_id: int) -> sqlite3.Row:
        row = self.conn.execute(
            PRODUCT_SELECT + " WHERE p.product_id = ?", (product_id,)
        ).fetchone()
        if row is None:
            raise NotFound(
                f"product {product_id} isn't in the local catalog; look the card up with"
                " find_cards first"
            )
        return row

    def cards_in_set(self, group_id: int) -> list[sqlite3.Row]:
        rows = self.conn.execute(
            PRODUCT_SELECT + " WHERE p.group_id = ? AND p.number IS NOT NULL", (group_id,)
        ).fetchall()
        return sorted(rows, key=lambda r: (number_sort_key(r["number"]), r["product_id"]))

    def prices_for(self, product_ids: Iterable[int]) -> dict[int, dict[str, sqlite3.Row]]:
        """{product_id: {printing: price row}} for whatever prices are cached."""
        ids = sorted(set(product_ids))
        found: dict[int, dict[str, sqlite3.Row]] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            for r in self.conn.execute(
                f"SELECT * FROM prices WHERE product_id IN ({_in(chunk)})", chunk
            ):
                found.setdefault(r["product_id"], {})[r["printing"]] = r
        return found

    def coverage(self, category_id: int) -> tuple[int, int]:
        """(sets whose card lists are cached, sets in the game)."""
        row = self.conn.execute(
            "SELECT COUNT(products_synced_at), COUNT(*) FROM groups WHERE category_id = ?",
            (category_id,),
        ).fetchone()
        return row[0], row[1]

    def find_cards(
        self, category_id: int, query: str, s: sqlite3.Row | None = None, limit: int = 20
    ) -> list[sqlite3.Row]:
        """Cards by name or collector number, within one set or across every cached set.

        A full Yu-Gi-Oh! number such as 'PHNI-EN008' names its own set, so that
        set is fetched even when none was given.
        """
        q = query.strip()
        if s is None and (code := ygo_set_code(q)):
            own = [
                m for m in self.match_sets(category_id, code) if fold(m["code"] or "") == fold(code)
            ]
            if len(own) == 1:
                s = own[0]
        if s is not None:
            self.ensure_cards(s)
            where, params = "p.group_id = ?", [s["group_id"]]
        else:
            where, params = "p.category_id = ?", [category_id]
        numeric = looks_like_number(q)
        if not numeric:
            longest = max(words(q), key=len, default="")
            where += " AND p.name LIKE ?"
            params.append(f"%{longest}%")
        pool = self.conn.execute(
            PRODUCT_SELECT + f" WHERE {where} AND p.number IS NOT NULL", params
        ).fetchall()

        if numeric:
            hits = [(0, r) for r in pool if number_matches(q, r["number"])]
        else:
            fq, qw = fold(q), words(q)
            hits = []
            for r in pool:
                full, base = fold(r["name"]), fold(base_name(r["name"]))
                name_words = words(r["name"])
                if fq in (full, base):
                    rank = 0
                elif base.startswith(fq):
                    rank = 1
                elif fq in full:
                    rank = 2
                elif all(any(nw.startswith(w) for nw in name_words) for w in qw):
                    rank = 3
                else:
                    continue
                hits.append((rank, r))

        def order(hit: tuple[int, sqlite3.Row]) -> tuple:
            rank, r = hit
            published = _day(r["published_on"])
            return (
                rank,
                -(published.toordinal() if published else 0),
                number_sort_key(r["number"]),
            )

        return [r for _, r in sorted(hits, key=order)[:limit]]

    def sync_game(
        self,
        category_id: int,
        budget_seconds: float | None = 45.0,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict:
        """Cache the card list of every set in a game (for find_cards without a set).

        Newest sets first. Stops at the time budget or at the first tcgcsv error,
        since a throttled client should back off rather than keep asking.
        """
        sets = self.sets(category_id)
        todo = [s for s in sets if not s["products_synced_at"] or self._cards_stale(s)]
        start = time.monotonic()
        pulled = 0
        for s in todo:
            if budget_seconds is not None and time.monotonic() - start > budget_seconds:
                break
            try:
                self._pull_cards(s)
            except TcgCsvError as exc:
                self.warn(f"stopped early: {exc}")
                break
            pulled += 1
            if progress:
                progress(pulled, len(todo), s["name"])
        synced, total = self.coverage(category_id)
        return {
            "sets_cached": synced,
            "sets_total": total,
            "pulled_now": pulled,
            "remaining": len(todo) - pulled,
        }


def open_catalog(path: str | Path | None = None) -> Catalog:
    """The catalog over the default (or given) database file, talking to tcgcsv.com."""
    return Catalog(connect(path or default_path()), TcgCsv())
