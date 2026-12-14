"""Command line entry point.

`serve` is what Claude starts. The other commands cover jobs too long or too
routine to run through Claude: a whole-game sync, the daily price refresh, and
imports or exports of a big CSV.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROG = "card-collection-mcp"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Track a trading card collection with TCGplayer prices (via tcgcsv.com).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        help="database file (default: $CARD_COLLECTION_MCP_DB or ~/.card-collection-mcp/tcg.db)",
    )
    sub = parser.add_subparsers(dest="command", metavar="command")
    sub.add_parser("serve", help="run the MCP server on stdio (this is what Claude starts)")
    sync = sub.add_parser("sync", help="cache every set's card list, for name search across sets")
    sync.add_argument("game", help="e.g. yugioh, pokemon, magic")
    sub.add_parser(
        "refresh", help="refresh prices for tracked sets and sets you own cards from (run daily)"
    )
    imp = sub.add_parser(
        "import", help="import a TCGplayer collection link, a CSV, or a saved collection page"
    )
    imp.add_argument("where", help="store.tcgplayer.com/collection/view/... link, or a file")
    imp.add_argument("--game", help="game, if the data doesn't say")
    imp.add_argument("--source", default="tcgplayer", help="label for this list")
    imp.add_argument(
        "--replace", action="store_true", help="replace what was imported from this source before"
    )
    imp.add_argument("--dry-run", action="store_true", help="check matching, write nothing")
    exp = sub.add_parser("export", help="write the collection to a CSV")
    exp.add_argument("csv", type=Path, nargs="?")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "serve":
        from card_collection_mcp.server import serve  # the MCP SDK is only needed here

        serve(args.db)
        return 0

    from card_collection_mcp import collection, importer
    from card_collection_mcp.catalog import TcgError, open_catalog

    catalog = open_catalog(args.db)
    try:
        if args.command == "sync":
            game = catalog.game(args.game)

            def progress(done: int, total: int, name: str) -> None:
                print(f"[{done}/{total}] {name}", file=sys.stderr)

            result = catalog.sync_game(game["category_id"], budget_seconds=None, progress=progress)
        elif args.command == "refresh":
            ids = collection.sets_in_use(catalog)
            left = catalog.refresh_prices(ids)
            result = {"sets": len(ids), "still_stale": left}
        elif args.command == "import":
            link = args.where if args.where.startswith(("http://", "https://")) else None
            result = importer.import_collection(
                catalog,
                path=None if link else args.where,
                url=link,
                game=args.game,
                source=args.source,
                replace=args.replace,
                dry_run=args.dry_run,
            )
        else:
            result = importer.export_csv(catalog, args.csv)
    except TcgError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 1
    finally:
        for warning in catalog.take_warnings():
            print(f"warning: {warning}", file=sys.stderr)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
