# State

*Keep this current. A stale state block is worse than none, because the agent
believes it.*

## What's done
- Scaffolded from the house template: uv + ruff + pytest + CI + pre-commit.
- MCP server (mcp 2.2, stdio) with 12 tools: find_sets, find_cards, add_cards,
  remove_cards, my_collection, set_completion (card / rarity / master), track_set,
  find_deals, shopping_list, import_collection, export_collection, sync_game.
- Catalog and daily prices pulled from tcgcsv.com per set on demand, cached in
  `~/.tcg-player/tcg.db`, with a price row per day a set is refreshed.
- CSV import matched by header name (TCGplayer-app shaped, plus a Product Line
  column for mixed games); export round-trips through it.
- CLI: serve, sync, refresh, import, export.
- Checked live on 2026-09-25: the stdio server against real tcgcsv data, and the
  Yu-Gi-Oh! Mass Entry line format on tcgplayer.com (lines landed on the exact
  products, including a Quarter Century Secret Rare).

## What's next
- Import the first real TCGplayer app export; add any header spellings it uses
  to `importer.COLUMNS` and a trimmed copy to the tests.
- Verify Mass Entry lines for Pokémon (built to TCGplayer's documented shape
  without the number; unverified).
- Run `tcg-player refresh` daily (Windows Task Scheduler) so price history, and
  with it falling-price deals, builds on days nobody asks.
- A want list for single cards outside set completion (deck building).

## What's blocked
Nothing.

## Decisions worth remembering
<!-- Append-only, newest first, dated. Record what you REJECTED and why -- that
     is the part that stops an idea being silently retried in six months. -->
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
