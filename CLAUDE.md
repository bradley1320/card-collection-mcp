# card-collection-mcp — working notes for Claude

Read `README.md` for what this is and `STATE.md` for where it is. This file is
only what is not obvious from the code. Keep it under 200 lines: past that,
adherence measurably drops.

## Environment
- Windows 11, PowerShell 5.1. `&&` is a parser error; use `;`.
- **uv only.** `uv run`, `uv add`, `uv sync`. Never bare `pip` or `python`.
- The user's live database is `~/.card-collection-mcp/tcg.db`. Point experiments at a
  scratch file with `--db` (CLI) or `CARD_COLLECTION_MCP_DB`, never at that one.

## Traps
<!-- The only comment category that reliably helps an agent: why the OBVIOUS
     approach fails. Write it the moment you lose the hour. -->
- TCGplayer's own API is closed to new developers. Don't suggest applying for a
  key or scraping tcgplayer.com; tcgcsv.com is the data source.
- tcgcsv blocks requests without an identifiable User-Agent and bans clients
  past 10,000 requests a day. Every fetch goes through `tcgcsv.TcgCsv`, which
  sets the UA and spaces requests ~100 ms apart. Keep it that way.
- tcgcsv has no SKU or condition prices. `lowPrice` is the cheapest listing in
  *any* condition; never present it as a Near Mint price.
- Yu-Gi-Oh! alternate rarities are separate products sharing one card number
  (PHNI-EN008 is an Ultra Rare *and* a Quarter Century Secret Rare). Match on
  number plus rarity or exact name, never number alone.
- Some sets have no code (`abbreviation` is empty, e.g. "Forbidden Legacy 1"),
  and some carry a `publishedOn` equal to tcgcsv's update time. Don't rely on
  either being meaningful.
- MCP SDK is v2: `from mcp.server import MCPServer`. The v1 `FastMCP` import
  path is gone. Sync tools run on worker threads, hence
  `check_same_thread=False` plus the lock in server.py.
- Raise `TcgError` for anything the user should read. server.py turns it into
  a `ToolError`; any other exception reaches Claude as a bare "Error executing
  tool" with the message stripped.
- TCGplayer Mass Entry rejects the *whole* list if one line isn't found, and
  short Yu-Gi-Oh! numbers ('099', 'EN001') aren't. Read massentry.py's
  docstring before changing the line format.
- Proving a Mass Entry line means Add to Cart, which lands on
  tcgplayer.com/cart; the auto-mode permission classifier has refused cart
  navigation before. Ask the user to check a link instead.

## Conventions
- Heavy deps are extras, imported inside the function that needs them.
- No versioned files or directories. No `_v2`, no `thing_final.py`. Edit the
  file; git has the history.
- Test fixtures are real tcgcsv responses from 2026-09-25, trimmed to a few
  cards. Extend them with more real rows rather than invented ones, so they
  keep tcgcsv's shape.
