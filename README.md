# card-collection-mcp

MCP server that tracks a trading card collection and prices the cards you're missing from TCGplayer data (via tcgcsv.com)

```bash
uv sync
claude mcp add card-collection-mcp --scope user -- uv run --directory "$PWD" card-collection-mcp serve
```

Then ask Claude things like *"import my TCGplayer export"*, *"what am I missing from
Phantom Nightmare, cheapest first?"* or *"make me a TCGplayer cart for everything under $1 I
still need from PHNI"*.

![Three tool calls and their JSON responses: set completion for Phantom Nightmare, the best deals among the missing cards, and a TCGplayer Mass Entry cart for everything under 50 cents](docs/session.png)

*The server's real responses over stdio on 2026-12-12, for a demo collection of five Phantom
Nightmare cards priced from tcgcsv's 2026-12-11 data. Lists are trimmed to fit; the full
responses carry every card and the whole Mass Entry link.*

**State:** works for Yu-Gi-Oh! and Pokémon, and any other game on TCGplayer should work the
same way. Yu-Gi-Oh! cart links have been checked on tcgplayer.com; Pokémon ones follow
TCGplayer's documented format but have not been tried there yet. Import from a TCGplayer
collection link was tested on a real 293-row collection, all of which matched. See
[STATE.md](STATE.md).

## Where the data comes from

TCGplayer no longer gives API keys to new developers. [tcgcsv.com](https://tcgcsv.com) republishes
TCGplayer's catalog and prices once a day (around 20:00 UTC), and this server pulls a set from
there the first time you ask about it. After that it refreshes only when tcgcsv has a newer update.

Your collection, the cached catalog and a day-by-day price history all live in one SQLite file,
`~/.card-collection-mcp/tcg.db` (set `CARD_COLLECTION_MCP_DB` to move it). Copy that file and you have a
complete backup.

## Tools Claude gets

| Tool | What it's for |
| --- | --- |
| `find_sets`, `find_cards` | Look up sets by name or code, and cards by name or number (`PHNI-EN008`, `125/197`) |
| `add_cards`, `remove_cards` | Change the collection, with printing and condition |
| `my_collection` | What you own and what it's worth |
| `set_completion` | Owned vs. missing for a set, plus what finishing it costs |
| `track_set` | Mark sets you're completing; these feed the overview and deals |
| `find_deals` | Missing cards listed well under market, or falling against their 30-day average; by default a deal must save at least $0.50, so bulk commons stay out |
| `shopping_list` | TCGplayer Mass Entry links for the cards you're buying |
| `import_collection`, `export_collection` | CSV in (TCGplayer app export) and out |
| `sync_game` | Cache every set in a game so name search covers all of them |

Completion comes in three levels:

- **card**: one of every card number
- **rarity**: every rarity version, e.g. both the Ultra Rare and the Quarter Century Secret Rare
- **master**: every rarity version in every printing, e.g. 1st Edition and Unlimited, or Normal
  and Reverse Holofoil

## Buying

`shopping_list` returns links to [TCGplayer Mass Entry](https://www.tcgplayer.com/massentry)
with the cards filled in. On that page, choose printing and condition under Item Options, then
press Add to Cart. In the cart, **Optimize** finds the cheapest mix of sellers, shipping
included. Nothing is bought without you.

## Getting your collection in

The best source is your collection's public link on TCGplayer,
`https://store.tcgplayer.com/collection/view/<number>`. Give it to Claude ("import my
collection from <link>"). Each row there carries TCGplayer's own product id, so every card
matches exactly. It takes one page request per import.

Two other routes work: paste that page's table into the chat, or import a CSV such as the
TCGplayer app's export. For the CSV, set the app's share format to CSV, then go to the
Collection tab, open a list, use the three-dot menu and choose Send via Email. Save it
anywhere, for example the git-ignored `_import/` folder.

A dry run comes first. To re-sync later, import again in replace mode: it swaps out what that
source imported before (after saving a backup) and leaves cards you added by hand alone.
Neither the page nor the pasted table records condition, so those cards count as Near Mint.

## Command line

```bash
uv run card-collection-mcp sync yugioh        # cache every Yu-Gi-Oh! set's card list (a few minutes)
uv run card-collection-mcp refresh            # refresh prices for tracked/owned sets; run daily
uv run card-collection-mcp import https://store.tcgplayer.com/collection/view/<number> --dry-run
uv run card-collection-mcp export             # CSV backup into ~/.card-collection-mcp/exports/
```

## Limits

- Prices are daily, not live.
- Prices are per printing, not per condition. `market` is what copies recently sold for. `low`
  is the cheapest current listing in *any* condition, before shipping, so a big gap is often a
  played copy.
- It can't see individual seller listings. TCGplayer's cart optimizer does the seller picking.
- Falling-price deals need a few days of price history, and history only builds on days a set
  gets refreshed (`card-collection-mcp refresh` as a daily task keeps it going).
