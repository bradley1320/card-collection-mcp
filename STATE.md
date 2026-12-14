# State

*Keep this current. A stale state block is worse than none, because the agent
believes it.*

## What's done
- Scaffolded from the house template: uv + ruff + pytest + CI + pre-commit.
- MCP server (mcp 2.2, stdio) with 12 tools: find_sets, find_cards, add_cards,
  remove_cards, my_collection, set_completion (card / rarity / master), track_set,
  find_deals, shopping_list, import_collection, export_collection, sync_game.
- Catalog and daily prices pulled from tcgcsv.com per set on demand, cached in
  `~/.card-collection-mcp/tcg.db`, with a price row per day a set is refreshed.
- Import from a public TCGplayer collection link (store.tcgplayer.com/
  collection/view/<id>), matched by TCGplayer product id; from that page's
  table pasted as text; and from CSVs matched by header name. Export
  round-trips through the CSV path.
- CLI: serve, sync, refresh, import, export.
- Checked live on 2026-09-25: the stdio server against real tcgcsv data; the
  Yu-Gi-Oh! Mass Entry line format on tcgplayer.com (lines landed on the exact
  products, including a Quarter Century Secret Rare); and a dry-run import of a
  real 293-row collection link, of which every row matched.

## What's next
- Try a real TCGplayer app CSV export; add any header spellings it uses to
  `importer.COLUMNS` and a trimmed copy to the tests.
- Verify Mass Entry lines for Pokémon (built to TCGplayer's documented shape
  without the number; unverified).
- Run `card-collection-mcp refresh` daily (Windows Task Scheduler) so price history, and
  with it falling-price deals, builds on days nobody asks.
- A want list for single cards outside set completion (deck building).

## What's blocked
Nothing.

## Decisions worth remembering
<!-- Append-only, newest first, dated. Record what you REJECTED and why -- that
     is the part that stops an idea being silently retried in six months. -->
- 2026-12-14: renamed from tcg-player to card-collection-mcp. The old name read
  as TCGplayer's own brand on a public repo. The command, the MCP server name,
  the `CARD_COLLECTION_MCP_DB` variable and the default database folder
  (`~/.card-collection-mcp/`) all changed with it.
- 2026-12-12: a deal must save at least $0.50 against market by default
  (`min_saving`). By percentage alone, 95 of 97 missing Phantom Nightmare cards
  were "deals", because a 1c listing against a 25c market is 96% off. Rejected
  raising `min_discount`: the bulk gaps are 90%+, so no percentage separates them.
- 2026-09-26: importing may fetch the user's own public collection page from
  tcgplayer.com, one request per import. That is not the scraping rejected
  below: it reads one page of the user's own data, never catalog or prices.
  Fetches are limited to tcgplayer.com collection links and send this
  project's own User-Agent.
- 2026-09-26: a printing named by TCGplayer (e.g. Limited) is kept on import
  even when tcgcsv has no price for it; recording the copy you own matters
  more than valuing it, and the note says it's unvalued.
- 2026-09-25: data from tcgcsv.com. Rejected the TCGplayer API (closed to new
  developers: "We are no longer granting new API access"), scraping
  tcgplayer.com (terms of service, and it breaks), and JustTCG (needs a key and
  has quotas for the same TCGplayer prices tcgcsv gives free).
- 2026-09-25: condition is stored but not priced. tcgcsv has no SKU/condition
  data, so values use the printing's market price.
- 2026-09-25: buying goes through Mass Entry and TCGplayer's cart optimizer,
  not listing-picking of our own: tcgcsv can't see listings, and TCGplayer
  already optimizes sellers and shipping.
- 2026-09-25: one SQLite file for catalog cache and collection, so one copy is
  a full backup. Imports are tagged with a `source` so re-importing a list
  replaces only that list.
