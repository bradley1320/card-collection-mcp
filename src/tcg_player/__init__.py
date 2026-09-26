"""MCP server that tracks a trading card collection and prices the cards you're missing from TCGplayer data (via tcgcsv.com)

Import contract, enforced by tests/test_import_surface.py: importing this
package must not pull any optional dependency. Heavy deps are declared in
[project.optional-dependencies] and imported inside the function that uses them.
"""

__all__ = []
