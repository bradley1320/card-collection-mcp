"""Collection CSVs in and out.

Import reads the TCGplayer app's export (Collection tab, open a list, the
three-dot menu, Send via Email, with CSV set as the share format) and anything
shaped like it. Columns are found by header name, so their order and any
extra columns don't matter. Export writes a CSV this importer reads back.
"""

from __future__ import annotations

import csv
import sqlite3
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from tcg_player.catalog import Catalog, TcgError
from tcg_player.collection import condition_name, resolve_printing
from tcg_player.db import backup, db_file
from tcg_player.text import base_name, fold, number_matches, number_sort_key

# Our field -> folded header spellings, most specific first.
COLUMNS: dict[str, tuple[str, ...]] = {
    "quantity": ("quantity", "qty", "count", "totalquantity", "addtoquantity"),
    "product_id": ("productid", "tcgplayerproductid", "tcgproductid"),
    "name": ("name", "productname", "cardname", "simplename", "card"),
    "set": ("set", "setname", "expansion"),
    "set_code": ("setcode", "setabbreviation", "setabbr"),
    "number": ("cardnumber", "number", "collectornumber", "cardno", "no"),
    "printing": ("printing", "finish", "variant", "foil"),
    "condition": ("condition",),
    "rarity": ("rarity",),
    "game": ("productline", "game", "category"),
}

EXPORT_HEADER = [
    "Game",
    "Set",
    "Set Code",
    "Card Number",
    "Name",
    "Rarity",
    "Printing",
    "Condition",
    "Quantity",
    "Product ID",
    "Source",
    "Market Price",
]


def _read(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    for encoding in ("utf-8-sig", "cp1252"):  # Excel re-saves CSVs as cp1252
        try:
            with path.open(newline="", encoding=encoding) as f:
                reader = csv.DictReader(f)
                return list(reader.fieldnames or []), list(reader)
        except UnicodeDecodeError:
            continue
    raise TcgError(f"{path.name} isn't readable text (expected a CSV)")


def map_columns(headers: list[str]) -> dict[str, str]:
    """Which header holds each field we understand."""
    by_fold = {fold(h): h for h in headers if h}
    found = {}
    for field, spellings in COLUMNS.items():
        for spelling in spellings:
            if spelling in by_fold:
                found[field] = by_fold[spelling]
                break
    return found


def match_product(
    cards: list[sqlite3.Row], product_id: str, number: str, name: str, rarity: str
) -> tuple[sqlite3.Row | None, str | None]:
    """The one card a CSV row means, or why it can't be pinned down."""
    if product_id.isdigit():
        for p in cards:
            if p["product_id"] == int(product_id):
                return p, None
    candidates = [p for p in cards if number_matches(number, p["number"])] if number else cards
    if name:
        full, short = fold(name), fold(base_name(name))
        named = [
            p for p in candidates if fold(p["name"]) == full or fold(base_name(p["name"])) == short
        ]
        # A number match survives a name spelled differently; a bare name must match.
        if named or not number:
            candidates = named
    if len(candidates) > 1 and rarity:
        same_rarity = [p for p in candidates if fold(p["rarity"] or "") == fold(rarity)]
        if same_rarity:
            candidates = same_rarity
    if len(candidates) > 1 and name:
        # 'Goblin Biker Dugg Charger' is the plain printing, not its '(Quarter Century...)' twin.
        exact = [p for p in candidates if fold(p["name"]) == fold(name)]
        if len(exact) == 1:
            candidates = exact
    if len(candidates) == 1:
        return candidates[0], None
    if not candidates:
        return None, "no such card in that set"
    shown = "; ".join(f"{p['name']} {p['number']} {p['rarity']}" for p in candidates[:4])
    return None, f"could be any of: {shown}"


def import_csv(
    catalog: Catalog,
    path: str | Path,
    game: str | None = None,
    source: str = "tcgplayer-app",
    replace: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    path = Path(path).expanduser()
    if not path.is_file():
        raise TcgError(f"no file at {path}")
    headers, rows = _read(path)
    cols = map_columns(headers)
    if "name" not in cols and "product_id" not in cols:
        raise TcgError(f"no card name column in {path.name}; its headers are {headers}")
    if "set" not in cols and "set_code" not in cols:
        raise TcgError(f"no set column in {path.name}; its headers are {headers}")
    default = catalog.game(game) if game else None

    games: dict[str, sqlite3.Row | str] = {}
    sets: dict[tuple[int, str, str], sqlite3.Row | str] = {}
    cards: dict[int, list[sqlite3.Row]] = {}
    matched: dict[tuple[int, str, str], int] = defaultdict(int)
    unmatched: list[dict[str, Any]] = []
    notes: list[str] = []
    rows_matched = 0

    for line, row in enumerate(rows, start=2):  # line 1 is the header

        def get(field: str, row: dict[str, str] = row) -> str:
            return (row.get(cols[field]) or "").strip() if field in cols else ""

        name, set_name, set_code = get("name"), get("set"), get("set_code")

        def miss(
            reason: str, line: int = line, name: str = name, where: str = set_name or set_code
        ):
            unmatched.append({"line": line, "name": name, "set": where, "reason": reason})

        if not any(v.strip() for v in row.values() if isinstance(v, str)):
            continue
        try:
            quantity = int(float(get("quantity") or 1))
        except ValueError:
            miss(f"quantity {get('quantity')!r} isn't a number")
            continue
        if quantity <= 0:
            continue

        game_text = get("game")
        if game_text:
            if game_text not in games:
                try:
                    games[game_text] = catalog.game(game_text)
                except TcgError as exc:
                    games[game_text] = str(exc)
            found_game = games[game_text]
        elif default is not None:
            found_game = default
        else:
            raise TcgError(f"{path.name} has no game column; say which game it is (game=...)")
        if isinstance(found_game, str):
            miss(found_game)
            continue

        key = (found_game["category_id"], fold(set_name), fold(set_code))
        if key not in sets:
            sets[key] = _resolve_set(catalog, found_game["category_id"], set_name, set_code)
        found_set = sets[key]
        if isinstance(found_set, str):
            miss(found_set)
            continue

        if found_set["group_id"] not in cards:
            found_set = catalog.ensure_set(found_set)
            cards[found_set["group_id"]] = catalog.cards_in_set(found_set["group_id"])
        product, why = match_product(
            cards[found_set["group_id"]], get("product_id"), get("number"), name, get("rarity")
        )
        if product is None:
            miss(why or "no match")
            continue

        printing, note = resolve_printing(catalog, product, get("printing"), strict=False)
        if note:
            notes.append(f"line {line}: {note}")
        try:
            condition = condition_name(get("condition"))
        except TcgError:
            condition = "Near Mint"
            notes.append(f"line {line}: condition {get('condition')!r} unknown, recorded as NM")
        matched[(product["product_id"], printing, condition)] += quantity
        rows_matched += 1

    result: dict[str, Any] = {
        "file": str(path),
        "columns_used": cols,
        "rows": len(rows),
        "rows_matched": rows_matched,
        "copies": sum(matched.values()),
        "distinct_entries": len(matched),
        "sets": len(cards),
        "unmatched_count": len(unmatched),
        "unmatched": unmatched[:50],
        "notes": notes[:30],
    }
    if dry_run:
        result["dry_run"] = "nothing was written; run again without dry_run to import"
        return result

    if replace:
        saved = backup(catalog.conn)
        result["backup"] = str(saved) if saved else None
    now = catalog.now().isoformat(timespec="seconds")
    with catalog.conn:
        if replace:
            gone = catalog.conn.execute("DELETE FROM collection WHERE source = ?", (source,))
            result["replaced_entries"] = gone.rowcount
        catalog.conn.executemany(
            "INSERT INTO collection (product_id, printing, condition, source, quantity,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (product_id, printing, condition, source) DO UPDATE SET"
            " quantity = quantity + excluded.quantity, updated_at = excluded.updated_at",
            [(pid, pr, cond, source, qty, now) for (pid, pr, cond), qty in matched.items()],
        )
    result["source"] = source
    return result


def _resolve_set(
    catalog: Catalog, category_id: int, set_name: str, set_code: str
) -> sqlite3.Row | str:
    """The set a CSV row names (by name, falling back to code), or why not."""
    last = "the row names no set"
    for query in (set_name, set_code):
        if not query:
            continue
        try:
            return catalog.resolve_set(category_id, query)
        except TcgError as exc:
            last = str(exc)
    return last


def export_csv(catalog: Catalog, path: str | Path | None = None) -> dict[str, Any]:
    if path is None:
        home = db_file(catalog.conn)
        folder = home.parent / "exports" if home else Path.cwd()
        path = folder / f"collection-{date.today().isoformat()}.csv"
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = catalog.conn.execute(
        "SELECT c.*, p.name, p.number, p.rarity, g.name AS set_name, g.code AS set_code,"
        " cat.display_name, cat.name AS game_name, pr.market"
        " FROM collection c JOIN products p ON p.product_id = c.product_id"
        " JOIN groups g ON g.group_id = p.group_id"
        " LEFT JOIN categories cat ON cat.category_id = p.category_id"
        " LEFT JOIN prices pr ON pr.product_id = c.product_id AND pr.printing = c.printing"
    ).fetchall()
    rows = sorted(
        rows,
        key=lambda r: (
            r["display_name"] or r["game_name"] or "",
            r["set_name"],
            number_sort_key(r["number"]),
        ),
    )
    with path.open("w", newline="", encoding="utf-8-sig") as f:  # BOM so Excel reads UTF-8
        writer = csv.writer(f)
        writer.writerow(EXPORT_HEADER)
        for r in rows:
            writer.writerow(
                [
                    r["display_name"] or r["game_name"],
                    r["set_name"],
                    r["set_code"] or "",
                    r["number"] or "",
                    r["name"],
                    r["rarity"] or "",
                    r["printing"],
                    r["condition"],
                    r["quantity"],
                    r["product_id"],
                    r["source"],
                    "" if r["market"] is None else f"{r['market']:.2f}",
                ]
            )
    return {"file": str(path), "entries": len(rows), "copies": sum(r["quantity"] for r in rows)}
