"""Getting a collection in, and back out.

Three shapes come in:

- The public view of a TCGplayer collection
  (store.tcgplayer.com/collection/view/<id>), fetched from its link or saved as
  HTML. Every row carries TCGplayer's product id, so matching is exact.
- That page's table copied and pasted as text (Have, Want, Trade, Name, Set,
  Low, Mid, High). Pasting often spreads one row over several lines.
- CSVs, such as the TCGplayer app's export (Collection tab, open a list, the
  three-dot menu, Send via Email, with CSV as the share format). Columns are
  found by header name, so their order and any extra columns don't matter.

The first two name each card with its printing in brackets, as in
'Nehshaddoll Genius - [1st Edition]', and carry no condition, so their cards
count as Near Mint. Export writes a CSV this importer reads back.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from card_collection_mcp.catalog import Catalog, TcgError
from card_collection_mcp.collection import condition_name, resolve_printing
from card_collection_mcp.db import backup, db_file
from card_collection_mcp.tcgcsv import USER_AGENT
from card_collection_mcp.text import base_name, fold, number_matches, number_sort_key

# Our field -> folded header spellings, most specific first.
COLUMNS: dict[str, tuple[str, ...]] = {
    "quantity": ("quantity", "qty", "count", "totalquantity", "addtoquantity", "have"),
    "want": ("want",),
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

COLLECTION_HOSTS = ("store.tcgplayer.com", "www.tcgplayer.com", "tcgplayer.com")
_NAME_WITH_PRINTING = re.compile(r"(?P<name>.+?)\s+-\s+\[(?P<printing>[^\]]+)\]")
_PASTE_HEADER = re.compile(r"^\s*have\s+want\s+trade\b", re.IGNORECASE)
_CELLS = re.compile(r"\t|\s{2,}")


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


def _split_printing(name: str) -> tuple[str, str]:
    """'Nehshaddoll Genius - [1st Edition]' -> ('Nehshaddoll Genius', '1st Edition')."""
    named = _NAME_WITH_PRINTING.fullmatch(name.strip())
    return (named["name"], named["printing"]) if named else (name.strip(), "")


# -- readers: each returns rows keyed by our field names, plus a "line" -------


def read_text(path: Path) -> str:
    for encoding in ("utf-8-sig", "cp1252"):  # Excel re-saves CSVs as cp1252
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    raise TcgError(f"{path.name} isn't readable text")


def fetch_collection_page(url: str) -> str:
    """The HTML of a public TCGplayer collection page. Only those URLs are fetched."""
    parts = urlparse(url)
    if parts.hostname not in COLLECTION_HOSTS or "/collection/" not in parts.path:
        raise TcgError(
            "that isn't a TCGplayer collection link (expected"
            " store.tcgplayer.com/collection/view/<number>)"
        )
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TcgError(f"couldn't load {url}: {exc}") from exc


class _CollectionPage(HTMLParser):
    """Header and rows of the collection table on a TCGplayer collection page."""

    def __init__(self) -> None:
        super().__init__()
        self.headers: list[str] = []
        self.rows: list[tuple[str, list[str]]] = []
        self._in_th = False
        self._row: tuple[str, list[str]] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        row_id = dict(attrs).get("id") or ""
        if tag == "tr" and row_id.startswith("StoreProductId_"):
            self._row = (row_id.removeprefix("StoreProductId_"), [])
        elif tag == "td" and self._row is not None:
            self._cell = []
        elif tag == "th" and not self.rows:
            self._in_th = True
            self.headers.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._row is not None and self._cell is not None:
            self._row[1].append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
        elif tag == "th":
            self._in_th = False

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)
        elif self._in_th:
            self.headers[-1] += data.strip()


def is_collection_page(text: str) -> bool:
    return "StoreProductId_" in text


def parse_collection_page(text: str) -> list[dict[str, str]]:
    page = _CollectionPage()
    page.feed(text)
    # The totals box above the table has its own <th>s; the table's header is
    # the last run of them, ending in the price columns.
    headers = page.headers[-len(page.rows[0][1]) :] if page.rows else []
    cols = map_columns(headers)
    rows = []
    for index, (product_id, cells) in enumerate(page.rows, start=1):
        by_header = dict(zip(headers, cells, strict=False))
        fields = {field: by_header.get(header, "") for field, header in cols.items()}
        fields["name"], fields["printing"] = _split_printing(fields.get("name", ""))
        fields["product_id"] = product_id
        fields["line"] = str(index)
        rows.append(fields)
    return rows


def is_pasted_table(text: str) -> bool:
    return "Open Image Preview" in text or bool(_PASTE_HEADER.match(text))


def parse_pasted_table(text: str) -> list[dict[str, str]]:
    """The collection table copied off tcgplayer.com and pasted as text.

    A pasted row arrives either on one tab-separated line or with Have, Want
    and Trade on lines of their own ahead of the name; both read the same.
    """
    rows: list[dict[str, str]] = []
    counts: list[str] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        if _PASTE_HEADER.match(raw):
            continue
        cells = [c.strip() for c in _CELLS.split(raw.strip()) if c.strip()]
        while cells and cells[0].isdigit():
            counts.append(cells.pop(0))
        if not cells:
            continue
        name, printing = _split_printing(cells[0].removeprefix("Open Image Preview"))
        if len(counts) >= 3:
            have, want = counts[-3], counts[-2]
        else:
            have, want = (counts[0] if counts else "1"), "0"
        rows.append(
            {
                "line": str(number),
                "quantity": have,
                "want": want,
                "name": name,
                "printing": printing,
                "set": cells[1] if len(cells) > 1 and not cells[1].startswith("$") else "",
            }
        )
        counts = []
    return rows


def parse_csv(text: str) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Rows keyed by our field names, and which header each field came from."""
    reader = csv.DictReader(io.StringIO(text))
    headers = list(reader.fieldnames or [])
    cols = map_columns(headers)
    if "name" not in cols and "product_id" not in cols:
        raise TcgError(f"no card name column in the CSV; its headers are {headers}")
    if "set" not in cols and "set_code" not in cols:
        raise TcgError(f"no set column in the CSV; its headers are {headers}")
    rows = []
    for row in reader:
        fields = {field: (row.get(header) or "").strip() for field, header in cols.items()}
        fields["line"] = str(reader.line_num)
        rows.append(fields)
    return rows, cols


# -- matching and writing -----------------------------------------------------


def match_product(
    cards: list[sqlite3.Row], product_id: str, number: str, name: str, rarity: str
) -> tuple[sqlite3.Row | None, str | None]:
    """The one card a row means, or why it can't be pinned down."""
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


def import_collection(
    catalog: Catalog,
    path: str | Path | None = None,
    text: str | None = None,
    url: str | None = None,
    game: str | None = None,
    source: str = "tcgplayer",
    replace: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Import from a collection link, a file, or text pasted into the chat."""
    origin: str | None = url or (str(path) if path else None)
    if url:
        text = fetch_collection_page(url)
    elif text is None:
        if path is None:
            raise TcgError("give a TCGplayer collection link, a file path, or the pasted text")
        path = Path(path).expanduser()
        if not path.is_file():
            raise TcgError(f"no file at {path}")
        text = read_text(path)
    cols = None
    if is_collection_page(text):
        rows, shape = parse_collection_page(text), "tcgplayer collection page"
    elif is_pasted_table(text):
        rows, shape = parse_pasted_table(text), "tcgplayer collection table (pasted)"
    else:
        (rows, cols), shape = parse_csv(text), "csv"
    default = catalog.game(game) if game else None

    games: dict[str, sqlite3.Row | str] = {}
    sets: dict[tuple[int, str, str], sqlite3.Row | str] = {}
    cards: dict[int, list[sqlite3.Row]] = {}
    matched: dict[tuple[int, str, str], int] = defaultdict(int)
    unmatched: list[dict[str, Any]] = []
    wanted: list[dict[str, Any]] = []
    notes: list[str] = []
    rows_matched = 0

    for row in rows:
        line, name = row["line"], row.get("name", "")
        set_name, set_code = row.get("set", ""), row.get("set_code", "")

        def miss(
            reason: str, line: str = line, name: str = name, where: str = set_name or set_code
        ):
            unmatched.append({"line": int(line), "name": name, "set": where, "reason": reason})

        if not (name or row.get("product_id")):
            continue
        if row.get("want", "").isdigit() and int(row["want"]) > 0:
            wanted.append({"name": name, "set": set_name, "want": int(row["want"])})
        try:
            quantity = int(float(row.get("quantity") or 1))
        except ValueError:
            miss(f"quantity {row.get('quantity')!r} isn't a number")
            continue
        if quantity <= 0:
            continue

        game_text = row.get("game", "")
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
            raise TcgError("the data doesn't say which game it is; pass game (e.g. 'Yu-Gi-Oh!')")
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
            cards[found_set["group_id"]],
            row.get("product_id", ""),
            row.get("number", ""),
            name,
            row.get("rarity", ""),
        )
        if product is None:
            miss(why or "no match")
            continue

        printing, note = resolve_printing(catalog, product, row.get("printing"), strict=False)
        if note:
            notes.append(f"line {line}: {note}")
        try:
            condition = condition_name(row.get("condition"))
        except TcgError:
            condition = "Near Mint"
            notes.append(f"line {line}: condition {row.get('condition')!r} unknown, recorded as NM")
        matched[(product["product_id"], printing, condition)] += quantity
        rows_matched += 1

    result: dict[str, Any] = {
        "from": origin or "pasted text",
        "format": shape,
        "rows": len(rows),
        "rows_matched": rows_matched,
        "copies": sum(matched.values()),
        "distinct_entries": len(matched),
        "sets": len(cards),
        "unmatched_count": len(unmatched),
        "unmatched": unmatched[:50],
        "notes": notes[:30],
    }
    if cols is not None:
        result["columns_used"] = cols
    if wanted:
        result["marked_want"] = {
            "count": len(wanted),
            "cards": wanted[:30],
            "note": "Want counts aren't imported; only cards you Have are.",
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
    """The set a row names (by name, falling back to code), or why not."""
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
