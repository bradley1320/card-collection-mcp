"""The MCP server: the tools Claude uses on your collection.

Tool bodies stay thin; the logic lives in catalog, collection, importer and
massentry so it can be tested without an MCP session.
"""

import functools
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from card_collection_mcp import collection as col
from card_collection_mcp import importer, massentry
from card_collection_mcp.catalog import Catalog, TcgError, game_label, open_catalog, set_label
from card_collection_mcp.tcgcsv import VERSION

INSTRUCTIONS = """\
Tracks the user's own trading card collection and prices it with TCGplayer data
(via tcgcsv.com, refreshed once a day around 20:00 UTC). Works for any game on
TCGplayer: Yu-Gi-Oh!, Pokemon, Magic, Lorcana and the rest.

- Cards are identified by TCGplayer product_id: look them up with find_cards,
  then add_cards / remove_cards.
- "What am I missing?" is set_completion. Buying is shopping_list: it returns
  TCGplayer Mass Entry links, and TCGplayer's cart optimizer picks the sellers.
- Prices are per printing, not per condition. `market` is what copies recently
  sold for; `low` is the cheapest current listing in any condition, before
  shipping.
- game can be left out once the collection has cards: it defaults to the game
  with the most cards in it.
- When listing cards, link each one with its TCGplayer url.
"""

Game = Annotated[
    str | None,
    Field(description="Game, e.g. 'Yu-Gi-Oh!', 'Pokemon', 'Magic'. Defaults to your main game."),
]
SetName = Annotated[
    str | None,
    Field(description="Set name, set code (e.g. 'Phantom Nightmare' or 'PHNI') or set id"),
]
Level = Annotated[
    Literal["card", "rarity", "master"] | None,
    Field(
        description="card: one of every card number; rarity: every rarity version of every"
        " card; master: every rarity in every printing (1st Edition/Unlimited, Normal/Reverse"
        " Holofoil). Defaults to the level the set is tracked at, else 'card'."
    ),
]


class CardToAdd(BaseModel):
    product_id: int = Field(description="TCGplayer product id, from find_cards")
    quantity: int = Field(1, ge=1)
    printing: str | None = Field(
        None,
        description="e.g. '1st Edition', 'Unlimited', 'Holofoil', 'Reverse Holofoil'. Needed"
        " only when the card comes in more than one.",
    )
    condition: str = Field(
        "Near Mint",
        description="Near Mint, Lightly Played, Moderately Played, Heavily Played or Damaged",
    )


class CardToRemove(BaseModel):
    product_id: int = Field(description="TCGplayer product id")
    quantity: int = Field(1, ge=1)
    printing: str | None = Field(None, description="Which printing, if you own several")
    condition: str | None = Field(None, description="Which condition, if you own several")


def build_server(catalog: Catalog) -> MCPServer:
    server = MCPServer("card-collection-mcp", instructions=INSTRUCTIONS, version=VERSION)
    # Sync tools run on worker threads and share one SQLite connection.
    lock = threading.Lock()

    def tool(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> dict[str, Any]:
            with lock:
                try:
                    result = fn(*args, **kwargs)
                except TcgError as exc:
                    raise ToolError(" ".join([str(exc), *catalog.take_warnings()])) from exc
                warnings = catalog.take_warnings()
                if warnings:
                    result["warnings"] = warnings
                return result

        server.tool()(run)
        return fn

    def pick_game(game: str | None):
        if game:
            return catalog.game(game)
        found = col.default_game(catalog)
        if found is None:
            raise TcgError("which game? Pass game, e.g. 'Yu-Gi-Oh!' or 'Pokemon'.")
        return found

    def pick_set(set_name: str, game: str | None):
        g = pick_game(game)
        return g, catalog.resolve_set(g["category_id"], set_name)

    @tool
    def find_sets(
        game: Annotated[str, Field(description="Game, e.g. 'Yu-Gi-Oh!' or 'Pokemon'")],
        query: Annotated[str, Field(description="Part of a set name, or a set code")] = "",
        limit: int = 20,
    ) -> dict[str, Any]:
        """Find sets by name or code (newest first), with how many of their cards you own.
        Leave query empty to list the latest releases."""
        g = catalog.game(game)
        sets = (
            catalog.match_sets(g["category_id"], query)
            if query.strip()
            else catalog.sets(g["category_id"])
        )[:limit]
        ids = [s["group_id"] for s in sets]
        owned = dict(
            catalog.conn.execute(
                "SELECT p.group_id, SUM(c.quantity) FROM collection c JOIN products p"
                f" USING (product_id) WHERE p.group_id IN ({','.join('?' * len(ids))})"
                " GROUP BY p.group_id",
                ids,
            ).fetchall()
        )
        return {
            "game": game_label(g),
            "sets": [
                {
                    "set_id": s["group_id"],
                    "name": s["name"],
                    "code": s["code"],
                    "released": (s["published_on"] or "")[:10] or None,
                    "cards_you_own": owned.get(s["group_id"], 0),
                    "tracked": col.tracked_level(catalog, s["group_id"]),
                }
                for s in sets
            ],
        }

    @tool
    def find_cards(
        query: Annotated[
            str,
            Field(description="Card name ('Ash Blossom') or number ('PHNI-EN008', '125/197')"),
        ],
        game: Game = None,
        set_name: SetName = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Find cards and their product_id, with each printing's market and cheapest-listing
        price and how many you own. Give set_name when you know it; without one, only sets
        already cached are searched (sync_game caches a whole game)."""
        g = pick_game(game)
        s = catalog.resolve_set(g["category_id"], set_name) if set_name else None
        products = catalog.find_cards(g["category_id"], query, s, limit)
        result: dict[str, Any] = {"cards": col.card_results(catalog, products)}
        if s is None:
            cached, total = catalog.coverage(g["category_id"])
            if cached < total:
                result["coverage"] = (
                    f"searched the {cached} of {total} {game_label(g)} sets cached so far;"
                    " pass set_name, or run sync_game to search them all"
                )
        return result

    @tool
    def add_cards(cards: list[CardToAdd]) -> dict[str, Any]:
        """Add cards to the collection by product_id (from find_cards). All or nothing: if
        any entry is wrong, nothing is added."""
        return col.add_cards(catalog, [c.model_dump() for c in cards])

    @tool
    def remove_cards(cards: list[CardToRemove]) -> dict[str, Any]:
        """Remove copies from the collection (sold, traded, lost). Asks for printing or
        condition when you own the card in more than one."""
        return col.remove_cards(catalog, [c.model_dump() for c in cards])

    @tool
    def my_collection(
        query: Annotated[str, Field(description="Filter by card name, number or set")] = "",
        game: Annotated[str | None, Field(description="Only this game")] = None,
        set_name: SetName = None,
        sort: Literal["value", "name", "set", "recent"] = "value",
        limit: int = 50,
    ) -> dict[str, Any]:
        """What you own, with market value per entry and totals (copies, value)."""
        g = catalog.game(game) if game else None
        s = None
        if set_name:
            s = catalog.resolve_set((g or pick_game(None))["category_id"], set_name)
        return col.my_collection(
            catalog,
            category_id=g["category_id"] if g else None,
            group_id=s["group_id"] if s else None,
            query=query,
            sort=sort,
            limit=limit,
        )

    @tool
    def set_completion(
        set_name: SetName = None,
        game: Game = None,
        level: Level = None,
        rarity: Annotated[
            list[str] | None,
            Field(description="Only these rarities, e.g. ['Quarter Century Secret Rare']"),
        ] = None,
        max_price: Annotated[
            float | None, Field(description="Only list missing cards at or under this price")
        ] = None,
        sort: Literal["number", "price"] = "number",
        limit: int = 100,
    ) -> dict[str, Any]:
        """How complete a set is, which cards are missing (cheapest version of each) and
        what finishing it would cost. With no set_name, summarises every tracked set."""
        if not set_name:
            result = col.overview(catalog)
            if not result["tracked_sets"]:
                result["hint"] = "no tracked sets yet; name a set, or track one with track_set"
            return result
        _, s = pick_set(set_name, game)
        chosen = level or col.tracked_level(catalog, s["group_id"]) or "card"
        return col.completion(catalog, s, chosen, rarity, max_price, sort, limit)

    @tool
    def track_set(
        set_name: Annotated[str, Field(description="Set name, code or id")],
        game: Game = None,
        level: Annotated[
            Literal["card", "rarity", "master"],
            Field(description="How complete you want it: card, rarity or master"),
        ] = "card",
        stop: Annotated[bool, Field(description="True to stop tracking the set")] = False,
    ) -> dict[str, Any]:
        """Mark a set as one you're completing. Tracked sets feed the set_completion
        overview, find_deals and the daily price refresh."""
        _, s = pick_set(set_name, game)
        if stop:
            return {"untracked": set_label(s), "was_tracked": col.untrack_set(catalog, s)}
        col.track_set(catalog, s, level)
        c = col.completion(catalog, s, level, limit=0)
        return {
            "tracking": c["set"],
            **{k: c[k] for k in ("level", "owned", "total", "percent", "cost_to_complete")},
        }

    @tool
    def find_deals(
        set_name: SetName = None,
        game: Game = None,
        min_discount: Annotated[
            float,
            Field(description="Minimum gap between cheapest listing and market, 0.2 = 20%"),
        ] = 0.2,
        max_price: float | None = None,
        limit: int = 30,
        min_saving: Annotated[
            float,
            Field(description="Minimum dollars saved against market; 0 includes bulk cards"),
        ] = 0.5,
    ) -> dict[str, Any]:
        """Missing cards selling well under market right now, or whose market price has
        fallen against its 30-day average. Looks at tracked sets unless a set is named."""
        if set_name:
            _, s = pick_set(set_name, game)
            sets = [(s, col.tracked_level(catalog, s["group_id"]) or "card")]
        else:
            sets = col.tracked_sets(catalog)
            if not sets:
                raise TcgError("no tracked sets yet; name a set or track one with track_set")
        return col.find_deals(catalog, sets, min_discount, max_price, limit, min_saving)

    @tool
    def shopping_list(
        set_name: SetName = None,
        game: Game = None,
        product_ids: Annotated[
            list[int] | None, Field(description="Buy exactly these cards instead of a set's gaps")
        ] = None,
        level: Level = None,
        rarity: list[str] | None = None,
        max_price: float | None = None,
    ) -> dict[str, Any]:
        """Turn cards to buy into TCGplayer Mass Entry links: a set's missing cards
        (optionally filtered by rarity or max_price) or specific product_ids."""
        if product_ids:
            products = [catalog.product(pid) for pid in product_ids]
            entries = [
                {**card, "market": _first(card, "market"), "low": _first(card, "low")}
                for card in col.card_results(catalog, products)
            ]
            game_row = catalog.game(products[0]["category_id"])
        elif set_name:
            game_row, s = pick_set(set_name, game)
            chosen = level or col.tracked_level(catalog, s["group_id"]) or "card"
            gaps = col.completion(catalog, s, chosen, rarity, max_price, "price", None)
            entries = [{**m, "set_code": s["code"]} for m in gaps["missing"]]
        else:
            raise TcgError("name a set (to buy its missing cards) or pass product_ids")
        if not entries:
            return {"cards": 0, "note": "nothing to buy with those filters"}
        return massentry.shopping_list(game_row["name"], entries)

    @tool
    def import_collection(
        url: Annotated[
            str | None,
            Field(description="Public TCGplayer collection link (collection/view/<number>)"),
        ] = None,
        path: Annotated[
            str | None, Field(description="A CSV, or a saved TCGplayer collection page")
        ] = None,
        text: Annotated[
            str | None,
            Field(description="The collection table or a CSV, as pasted into the chat"),
        ] = None,
        game: Annotated[
            str | None,
            Field(
                description="Game, if the data doesn't say: TCGplayer app CSVs and pasted "
                "tables don't, so pass it for those unless the collection already has cards"
            ),
        ] = None,
        source: Annotated[
            str, Field(description="Label for this list, e.g. 'tcgplayer' or 'binder 2'")
        ] = "tcgplayer",
        replace: Annotated[
            bool,
            Field(
                description="Replace everything previously imported under the same source"
                " (to re-sync from the same link or a fresh export). A backup is saved first."
            ),
        ] = False,
        dry_run: Annotated[
            bool, Field(description="Check matching without writing anything")
        ] = False,
    ) -> dict[str, Any]:
        """Import a collection from a public TCGplayer collection link (exact: it carries
        product ids), a CSV such as the TCGplayer app's export, or the collection table
        pasted as text. Try dry_run first. Cards added by hand are never touched."""
        return importer.import_collection(catalog, path, text, url, game, source, replace, dry_run)

    @tool
    def export_collection(
        path: Annotated[
            str | None,
            Field(description="Where to write; defaults to ~/.card-collection-mcp/exports/"),
        ] = None,
    ) -> dict[str, Any]:
        """Write the whole collection to a CSV (a backup, or for a spreadsheet)."""
        return importer.export_csv(catalog, path)

    @tool
    def sync_game(
        game: Annotated[str, Field(description="Game to cache, e.g. 'Yu-Gi-Oh!'")],
        budget_seconds: Annotated[
            float, Field(description="Stop after about this long; call again to continue")
        ] = 45,
    ) -> dict[str, Any]:
        """Cache the card list of every set in a game, so find_cards can search all sets by
        name. Big games take a few calls: call again while 'remaining' is above zero."""
        g = catalog.game(game)
        progress = catalog.sync_game(g["category_id"], budget_seconds=min(budget_seconds, 55))
        return {"game": game_label(g), **progress}

    return server


def _first(card: dict[str, Any], field: str) -> float | None:
    """A card's price in its cheapest printing."""
    prices = [p[field] for p in card["printings"] if p[field] is not None]
    return min(prices) if prices else None


def serve(db_path: Path | None = None) -> None:
    """Run over stdio; this is what Claude Code starts."""
    build_server(open_catalog(db_path)).run()
