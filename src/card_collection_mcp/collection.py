"""Your cards: adding, removing, listing, set completion and deals.

Values use TCGplayer's market price for the card's printing. Prices are not
per condition (tcgcsv has no condition-level data), so a played copy is
valued like a Near Mint one.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import timedelta
from typing import Any

from card_collection_mcp.catalog import Ambiguous, Catalog, NotFound, TcgError, set_label
from card_collection_mcp.text import fold, number_matches, number_sort_key

CONDITIONS = ("Near Mint", "Lightly Played", "Moderately Played", "Heavily Played", "Damaged")
_CONDITION_ALIASES = {
    "nm": "Near Mint",
    "mint": "Near Mint",
    "lp": "Lightly Played",
    "mp": "Moderately Played",
    "hp": "Heavily Played",
    "dmg": "Damaged",
    "d": "Damaged",
}

# What one slot of a set is, at each completion level.
LEVELS = {
    "card": "one copy of every card number, in any rarity or printing",
    "rarity": "every rarity version of every card (e.g. the Ultra Rare and the"
    " Quarter Century Secret Rare of the same card)",
    "master": "every rarity version in every printing (1st Edition and Unlimited,"
    " Normal and Reverse Holofoil)",
}

# Printing words people use -> TCGplayer subTypeNames to try, in order.
_PRINTING_ALIASES = {
    "1st": ("1st Edition",),
    "1ed": ("1st Edition",),
    "1stedition": ("1st Edition",),
    "firstedition": ("1st Edition",),
    "unl": ("Unlimited",),
    "unlimited": ("Unlimited",),
    "foil": ("Foil", "Holofoil"),
    "holo": ("Holofoil",),
    "reverse": ("Reverse Holofoil",),
    "reverseholo": ("Reverse Holofoil",),
    "nonfoil": ("Normal",),
    "regular": ("Normal",),
}
# With nothing to go on, an import assumes the plainest printing on offer.
_PLAIN_PRINTINGS = ("Normal", "Unlimited", "1st Edition")
# TCGplayer printing names. A product can be sold in one of these while tcgcsv
# has no price row for it (TCGplayer's own collection had a Time Thief Perpetua
# as Limited, priced only as 1st Edition), so a name from this list is kept as
# given rather than swapped for a printing that has a price.
_TCGPLAYER_PRINTINGS = {
    fold(p): p
    for p in (
        "1st Edition",
        "Unlimited",
        "Limited",
        "Normal",
        "Foil",
        "Holofoil",
        "Reverse Holofoil",
        "1st Edition Holofoil",
        "Unlimited Holofoil",
    )
}


def _now_iso(catalog: Catalog) -> str:
    return catalog.now().isoformat(timespec="seconds")


def _in(ids: list[int]) -> str:
    return ",".join("?" * len(ids))


def _money(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def condition_name(text: str | None) -> str:
    """'NM', 'near mint', 'Near Mint 1st Edition' -> 'Near Mint'. Blank means Near Mint."""
    if not text or not text.strip():
        return "Near Mint"
    f = fold(text)
    for c in CONDITIONS:
        if fold(c) == f:
            return c
    if f in _CONDITION_ALIASES:
        return _CONDITION_ALIASES[f]
    # The TCGplayer app folds the printing into the condition: 'Lightly Played Foil'.
    for c in CONDITIONS:
        if f.startswith(fold(c)):
            return c
    raise TcgError(f"unknown condition {text!r}; use {', '.join(CONDITIONS)} (or NM/LP/MP/HP/DMG)")


def printings_of(catalog: Catalog, product: sqlite3.Row) -> list[str]:
    return sorted(catalog.prices_for([product["product_id"]]).get(product["product_id"], {}))


def resolve_printing(
    catalog: Catalog, product: sqlite3.Row, printing: str | None, strict: bool
) -> tuple[str, str | None]:
    """(printing to store, a note if it was guessed or can't be valued).

    Strict (a person adding a card) refuses to guess between printings. Lenient
    (an import) takes the plainest printing on offer and says so.
    """
    known = printings_of(catalog, product)
    label = f"{product['name']} ({product['set_name']})"
    if printing and printing.strip():
        f = fold(printing)
        for k in known:
            if fold(k) == f:
                return k, None
        for alias in _PRINTING_ALIASES.get(f, ()):
            if alias in known:
                return alias, None
        if not known:
            return printing.strip(), None
        if f in _TCGPLAYER_PRINTINGS:
            kept = _TCGPLAYER_PRINTINGS[f]
            return kept, f"{label}: {kept} has no TCGplayer price right now, so it isn't valued"
        if strict:
            raise TcgError(f"{label} comes as {', '.join(known)}, not {printing!r}")
        chosen = _plainest(known)
        return chosen, f"{label}: no {printing!r} printing, recorded as {chosen}"
    if len(known) == 1:
        return known[0], None
    if not known:
        return _set_default_printing(catalog, product["group_id"]), None
    if strict:
        raise Ambiguous(f"{label} printing", known)
    return _plainest(known), None


def _plainest(known: list[str]) -> str:
    return next((p for p in _PLAIN_PRINTINGS if p in known), known[0])


def _set_default_printing(catalog: Catalog, group_id: int) -> str:
    row = catalog.conn.execute(
        "SELECT pr.printing, COUNT(*) AS n FROM prices pr JOIN products p USING (product_id)"
        " WHERE p.group_id = ? GROUP BY pr.printing ORDER BY n DESC LIMIT 1",
        (group_id,),
    ).fetchone()
    return row["printing"] if row else "Normal"


def _card_view(product: sqlite3.Row) -> dict[str, Any]:
    return {
        "product_id": product["product_id"],
        "name": product["name"],
        "set": product["set_name"],
        "set_code": product["set_code"],
        "number": product["number"],
        "rarity": product["rarity"],
        "url": product["url"],
    }


def owned_quantities(catalog: Catalog, product_ids: list[int]) -> dict[int, int]:
    if not product_ids:
        return {}
    rows = catalog.conn.execute(
        f"SELECT product_id, SUM(quantity) AS q FROM collection"
        f" WHERE product_id IN ({_in(product_ids)}) GROUP BY product_id",
        product_ids,
    )
    return {r["product_id"]: r["q"] for r in rows}


def card_results(catalog: Catalog, products: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Cards as tools show them: identity, printings with prices, and how many you own."""
    for group_id in dict.fromkeys(p["group_id"] for p in products):
        catalog.ensure_prices(catalog.get_set(group_id))
    ids = [p["product_id"] for p in products]
    prices = catalog.prices_for(ids)
    owned = owned_quantities(catalog, ids)
    out = []
    for p in products:
        view = _card_view(p)
        view["printings"] = [
            {"printing": name, "market": _money(r["market"]), "low": _money(r["low"])}
            for name, r in sorted(prices.get(p["product_id"], {}).items())
        ]
        view["you_own"] = owned.get(p["product_id"], 0)
        out.append(view)
    return out


# -- changing the collection ------------------------------------------------


def add_cards(
    catalog: Catalog, items: list[dict[str, Any]], source: str = "manual"
) -> dict[str, Any]:
    """Add cards; all or nothing, so one bad entry doesn't leave half a batch in."""
    planned = []
    for item in items:
        product = catalog.product(int(item["product_id"]))
        catalog.ensure_prices(catalog.get_set(product["group_id"]))
        quantity = int(item.get("quantity") or 1)
        if quantity < 1:
            raise TcgError("quantity must be at least 1")
        printing, note = resolve_printing(catalog, product, item.get("printing"), strict=True)
        condition = condition_name(item.get("condition"))
        planned.append((product, printing, condition, quantity, note))

    now = _now_iso(catalog)
    with catalog.conn:
        for product, printing, condition, quantity, _note in planned:
            catalog.conn.execute(
                "INSERT INTO collection (product_id, printing, condition, source, quantity,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (product_id, printing, condition, source) DO UPDATE SET"
                " quantity = quantity + excluded.quantity, updated_at = excluded.updated_at",
                (product["product_id"], printing, condition, source, quantity, now),
            )
    owned = owned_quantities(catalog, [p["product_id"] for p, *_ in planned])
    added = []
    for product, printing, condition, quantity, note in planned:
        entry = {
            **_card_view(product),
            "printing": printing,
            "condition": condition,
            "quantity": quantity,
            "you_now_own": owned.get(product["product_id"], 0),
        }
        if note:
            entry["note"] = note
        added.append(entry)
    return {"added": added}


def remove_cards(catalog: Catalog, items: list[dict[str, Any]]) -> dict[str, Any]:
    """Remove copies; refuses to guess which printing or condition you meant."""
    planned = []
    for item in items:
        product = catalog.product(int(item["product_id"]))
        quantity = int(item.get("quantity") or 1)
        if quantity < 1:
            raise TcgError("quantity must be at least 1")
        rows = catalog.conn.execute(
            "SELECT * FROM collection WHERE product_id = ?", (product["product_id"],)
        ).fetchall()
        if item.get("printing"):
            wanted = {fold(item["printing"])} | {
                fold(a) for a in _PRINTING_ALIASES.get(fold(item["printing"]), ())
            }
            rows = [r for r in rows if fold(r["printing"]) in wanted]
        if item.get("condition"):
            condition = condition_name(item["condition"])
            rows = [r for r in rows if r["condition"] == condition]
        label = f"{product['name']} ({product['set_name']})"
        if not rows:
            raise NotFound(f"no {label} in the collection matching that")
        kinds = sorted({(r["printing"], r["condition"]) for r in rows})
        if len(kinds) > 1:
            held = defaultdict(int)
            for r in rows:
                held[(r["printing"], r["condition"])] += r["quantity"]
            raise Ambiguous(label, [f"{held[k]}x {k[0]}, {k[1]}" for k in kinds])
        have = sum(r["quantity"] for r in rows)
        if quantity > have:
            raise TcgError(f"you only have {have} of {label}")
        planned.append((product, rows, quantity))

    now = _now_iso(catalog)
    with catalog.conn:
        for _product, rows, quantity in planned:
            left = quantity
            # Hand-added copies go first; an imported list is refreshed by re-importing.
            for r in sorted(rows, key=lambda r: r["source"] != "manual"):
                take = min(left, r["quantity"])
                key = (r["product_id"], r["printing"], r["condition"], r["source"])
                if take == r["quantity"]:
                    catalog.conn.execute(
                        "DELETE FROM collection WHERE product_id = ? AND printing = ?"
                        " AND condition = ? AND source = ?",
                        key,
                    )
                else:
                    catalog.conn.execute(
                        "UPDATE collection SET quantity = quantity - ?, updated_at = ?"
                        " WHERE product_id = ? AND printing = ? AND condition = ? AND source = ?",
                        (take, now, *key),
                    )
                left -= take
                if not left:
                    break
    owned = owned_quantities(catalog, [p["product_id"] for p, *_ in planned])
    return {
        "removed": [
            {
                **_card_view(product),
                "printing": rows[0]["printing"],
                "condition": rows[0]["condition"],
                "quantity": quantity,
                "you_now_own": owned.get(product["product_id"], 0),
            }
            for product, rows, quantity in planned
        ]
    }


# -- looking at it ----------------------------------------------------------

_OWNED_SQL = """
SELECT c.product_id, c.printing, c.condition, SUM(c.quantity) AS quantity,
       MAX(c.updated_at) AS updated_at,
       p.name, p.number, p.rarity, p.url, p.group_id, p.category_id,
       g.name AS set_name, g.code AS set_code, g.published_on,
       cat.name AS game_name, cat.display_name,
       pr.market, pr.low
FROM collection c
JOIN products p ON p.product_id = c.product_id
JOIN groups g ON g.group_id = p.group_id
LEFT JOIN categories cat ON cat.category_id = p.category_id
LEFT JOIN prices pr ON pr.product_id = c.product_id AND pr.printing = c.printing
{where}
GROUP BY c.product_id, c.printing, c.condition
"""

SORTS = ("value", "name", "set", "recent")


def my_collection(
    catalog: Catalog,
    category_id: int | None = None,
    group_id: int | None = None,
    query: str = "",
    sort: str = "value",
    limit: int = 50,
) -> dict[str, Any]:
    if sort not in SORTS:
        raise TcgError(f"sort must be one of {', '.join(SORTS)}")
    clauses, params = [], []
    if category_id is not None:
        clauses.append("p.category_id = ?")
        params.append(category_id)
    if group_id is not None:
        clauses.append("p.group_id = ?")
        params.append(group_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    group_ids = [
        r[0]
        for r in catalog.conn.execute(
            f"SELECT DISTINCT p.group_id FROM collection c"
            f" JOIN products p ON p.product_id = c.product_id {where}",
            params,
        )
    ]
    catalog.refresh_prices(group_ids, budget_seconds=20)
    rows = catalog.conn.execute(_OWNED_SQL.format(where=where), params).fetchall()

    if query.strip():
        fq = fold(query)
        rows = [
            r
            for r in rows
            if fq in fold(r["name"])
            or number_matches(query, r["number"])
            or fq == fold(r["set_code"] or "")
            or fq == fold(r["set_name"])
        ]

    cards = []
    for r in rows:
        value = r["quantity"] * r["market"] if r["market"] is not None else None
        cards.append(
            {
                "product_id": r["product_id"],
                "name": r["name"],
                "game": r["display_name"] or r["game_name"],
                "set": r["set_name"],
                "set_code": r["set_code"],
                "number": r["number"],
                "rarity": r["rarity"],
                "printing": r["printing"],
                "condition": r["condition"],
                "quantity": r["quantity"],
                "market_each": _money(r["market"]),
                "value": _money(value),
                "url": r["url"],
                "_sort": (r["set_name"], number_sort_key(r["number"]), r["updated_at"]),
            }
        )
    if sort == "value":
        cards.sort(key=lambda c: -(c["value"] or 0))
    elif sort == "name":
        cards.sort(key=lambda c: c["name"].lower())
    elif sort == "set":
        cards.sort(key=lambda c: c["_sort"][:2])
    else:
        cards.sort(key=lambda c: c["_sort"][2], reverse=True)
    for c in cards:
        del c["_sort"]

    summary = {
        "distinct_cards": len({c["product_id"] for c in cards}),
        "copies": sum(c["quantity"] for c in cards),
        "market_value": _money(sum(c["value"] or 0 for c in cards)),
        "unpriced_entries": sum(1 for c in cards if c["market_each"] is None),
    }
    return {"summary": summary, "cards": cards[:limit], "showing": min(limit, len(cards))}


# -- set completion ---------------------------------------------------------


def _price(row: sqlite3.Row | None) -> float | None:
    if row is None:
        return None
    return row["market"] if row["market"] is not None else row["low"]


def completion(
    catalog: Catalog,
    s: sqlite3.Row,
    level: str = "card",
    rarity: list[str] | None = None,
    max_price: float | None = None,
    sort: str = "number",
    limit: int | None = 100,
) -> dict[str, Any]:
    """How much of a set you have, what's missing, and what finishing it costs."""
    if level not in LEVELS:
        raise TcgError(f"level must be one of {', '.join(LEVELS)}")
    if sort not in ("number", "price"):
        raise TcgError("sort must be 'number' or 'price'")
    s = catalog.ensure_set(s)
    cards = catalog.cards_in_set(s["group_id"])
    if rarity:
        wanted = {fold(r) for r in rarity}
        cards = [p for p in cards if fold(p["rarity"] or "") in wanted]
    prices = catalog.prices_for(p["product_id"] for p in cards)
    ids = [p["product_id"] for p in cards]
    owned_pairs = {
        (r["product_id"], r["printing"])
        for r in catalog.conn.execute(
            f"SELECT DISTINCT product_id, printing FROM collection"
            f" WHERE product_id IN ({_in(ids)})",
            ids,
        )
    }
    owned_products = {pid for pid, _ in owned_pairs}

    def options(p: sqlite3.Row) -> list[tuple[sqlite3.Row, str | None, sqlite3.Row | None]]:
        by_printing = prices.get(p["product_id"])
        if not by_printing:
            return [(p, None, None)]
        return [(p, name, row) for name, row in sorted(by_printing.items())]

    slots: list[tuple[bool, list]] = []
    if level == "card":
        by_number: dict[str, list[sqlite3.Row]] = defaultdict(list)
        for p in cards:
            by_number[fold(p["number"])].append(p)
        for products in by_number.values():
            owned = any(p["product_id"] in owned_products for p in products)
            slots.append((owned, [o for p in products for o in options(p)]))
    elif level == "rarity":
        for p in cards:
            slots.append((p["product_id"] in owned_products, options(p)))
    else:
        for p in cards:
            for option in options(p):
                _, printing, _ = option
                owned = (
                    (p["product_id"], printing) in owned_pairs
                    if printing
                    else p["product_id"] in owned_products
                )
                slots.append((owned, [option]))

    missing = []
    for owned, opts in slots:
        if owned:
            continue
        p, printing, row = min(opts, key=lambda o: (_price(o[2]) is None, _price(o[2]) or 0))
        missing.append(
            {
                "product_id": p["product_id"],
                "number": p["number"],
                "name": p["name"],
                "rarity": p["rarity"],
                "printing": printing,
                "market": _money(row["market"]) if row else None,
                "low": _money(row["low"]) if row else None,
                "url": p["url"],
            }
        )

    shown = missing
    if max_price is not None:
        shown = [m for m in missing if _entry_price(m) is not None and _entry_price(m) <= max_price]
    if sort == "price":
        shown = sorted(shown, key=lambda m: (_entry_price(m) is None, _entry_price(m) or 0))
    total = len(slots)
    owned_count = total - len(missing)
    result: dict[str, Any] = {
        "set": set_label(s),
        "set_id": s["group_id"],
        "level": level,
        "level_means": LEVELS[level],
        "owned": owned_count,
        "total": total,
        "percent": round(100 * owned_count / total, 1) if total else 0.0,
        "missing_count": len(missing),
        "cost_to_complete": _costs(missing),
        "prices_as_of": (s["prices_as_of"] or "")[:10] or None,
        "missing": shown if limit is None else shown[:limit],
    }
    if max_price is not None:
        result["missing_under_max_price"] = len(shown)
        result["cost_of_those"] = _costs(shown)
    if not total:
        result["note"] = "TCGplayer lists no cards for this set (yet)"
    return result


def _entry_price(entry: dict[str, Any]) -> float | None:
    return entry["market"] if entry["market"] is not None else entry["low"]


def _costs(entries: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "market": _money(sum(e["market"] for e in entries if e["market"] is not None)),
        "cheapest_listings": _money(sum(e["low"] for e in entries if e["low"] is not None)),
        "unpriced_cards": sum(1 for e in entries if e["market"] is None and e["low"] is None),
    }


# -- tracked sets and deals -------------------------------------------------


def track_set(catalog: Catalog, s: sqlite3.Row, level: str) -> None:
    if level not in LEVELS:
        raise TcgError(f"level must be one of {', '.join(LEVELS)}")
    with catalog.conn:
        catalog.conn.execute(
            "INSERT INTO tracked_sets (group_id, level, added_at) VALUES (?, ?, ?)"
            " ON CONFLICT (group_id) DO UPDATE SET level = excluded.level",
            (s["group_id"], level, _now_iso(catalog)),
        )


def untrack_set(catalog: Catalog, s: sqlite3.Row) -> bool:
    with catalog.conn:
        cur = catalog.conn.execute("DELETE FROM tracked_sets WHERE group_id = ?", (s["group_id"],))
    return cur.rowcount > 0


def tracked_sets(catalog: Catalog) -> list[tuple[sqlite3.Row, str]]:
    rows = catalog.conn.execute(
        "SELECT g.*, t.level AS tracked_level FROM tracked_sets t"
        " JOIN groups g ON g.group_id = t.group_id ORDER BY t.added_at"
    ).fetchall()
    return [(r, r["tracked_level"]) for r in rows]


def tracked_level(catalog: Catalog, group_id: int) -> str | None:
    row = catalog.conn.execute(
        "SELECT level FROM tracked_sets WHERE group_id = ?", (group_id,)
    ).fetchone()
    return row["level"] if row else None


def overview(catalog: Catalog) -> dict[str, Any]:
    sets = []
    for s, level in tracked_sets(catalog):
        c = completion(catalog, s, level=level, limit=0)
        sets.append(
            {
                k: c[k]
                for k in (
                    "set",
                    "set_id",
                    "level",
                    "owned",
                    "total",
                    "percent",
                    "missing_count",
                    "cost_to_complete",
                )
            }
        )
    return {"tracked_sets": sets}


def _trend(catalog: Catalog, product_id: int, printing: str, market: float) -> dict[str, Any]:
    since = (catalog.now() - timedelta(days=30)).date().isoformat()
    history = [
        r["market"]
        for r in catalog.conn.execute(
            "SELECT market FROM price_history WHERE product_id = ? AND printing = ?"
            " AND day >= ? AND market IS NOT NULL",
            (product_id, printing, since),
        )
    ]
    if len(history) < 3:
        return {}
    average = sum(history) / len(history)
    return {
        "avg_30d": _money(average),
        "min_30d": _money(min(history)),
        "vs_30d_avg": round(market / average - 1, 2) if average else None,
    }


def find_deals(
    catalog: Catalog,
    sets: list[tuple[sqlite3.Row, str]],
    min_discount: float = 0.2,
    max_price: float | None = None,
    limit: int = 30,
    min_saving: float = 0.5,
) -> dict[str, Any]:
    """Missing cards whose cheapest listing sits well under market, or whose market
    price has dropped against its own 30-day average.

    A deal must also be worth at least `min_saving` dollars. Percentages alone make every
    bulk common a deal: a $0.01 listing against a $0.25 market is 96% off, and on a real
    set that flagged 95 of 97 missing cards, so the list said nothing."""
    deals = []
    for s, level in sets:
        for m in completion(catalog, s, level=level, limit=None)["missing"]:
            market, low = m["market"], m["low"]
            if market is None or low is None or market <= 0 or not m["printing"]:
                continue
            if max_price is not None and low > max_price:
                continue
            discount = round(1 - low / market, 2)
            trend = _trend(catalog, m["product_id"], m["printing"], market)
            # A falling price on a card worth less than the minimum saving is noise too.
            falling = (trend.get("vs_30d_avg") or 0) <= -0.10 and market >= min_saving
            if (discount >= min_discount and market - low >= min_saving) or falling:
                deals.append({**m, "set": s["name"], "discount_vs_market": discount, **trend})
    deals.sort(key=lambda d: (-d["discount_vs_market"], d.get("vs_30d_avg") or 0))
    return {
        "deals": deals[:limit],
        "found": len(deals),
        "sets_checked": [set_label(s) for s, _ in sets],
        "how_to_read": "low is the cheapest current listing in any condition, before"
        " shipping; market is what copies recently sold for. A big gap is often a played"
        " copy, so check condition on TCGplayer before buying.",
    }


def default_game(catalog: Catalog) -> sqlite3.Row | None:
    """The game you own the most cards from (or track a set in)."""
    row = (
        catalog.conn.execute(
            "SELECT p.category_id FROM collection c JOIN products p USING (product_id)"
            " GROUP BY p.category_id ORDER BY SUM(c.quantity) DESC LIMIT 1"
        ).fetchone()
        or catalog.conn.execute(
            "SELECT g.category_id FROM tracked_sets t JOIN groups g USING (group_id) LIMIT 1"
        ).fetchone()
    )
    return catalog.game(row[0]) if row else None


def sets_in_use(catalog: Catalog) -> list[int]:
    """Sets you own cards from or track: the ones worth refreshing prices for daily."""
    return [
        r[0]
        for r in catalog.conn.execute(
            "SELECT DISTINCT p.group_id FROM collection c JOIN products p USING (product_id)"
            " UNION SELECT group_id FROM tracked_sets"
        )
    ]
