"""Track a trading card collection with Claude and price the cards you're missing.

TCGplayer's catalog and daily prices come from tcgcsv.com, the collection lives
in a local SQLite file, and `card-collection-mcp serve` exposes both as MCP tools.

Import contract, enforced by tests/test_import_surface.py: importing this
package must not pull any optional dependency. Heavy deps are declared in
[project.optional-dependencies] and imported inside the function that uses them.
"""

__all__ = []
