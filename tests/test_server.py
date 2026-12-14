"""The tools as Claude sees them, through an in-memory MCP client."""

import pytest
from mcp import Client

from card_collection_mcp.server import build_server

TOOLS = {
    "find_sets",
    "find_cards",
    "add_cards",
    "remove_cards",
    "my_collection",
    "set_completion",
    "track_set",
    "find_deals",
    "shopping_list",
    "import_collection",
    "export_collection",
    "sync_game",
}


@pytest.mark.anyio
async def test_every_tool_is_listed_with_a_description(catalog):
    async with Client(build_server(catalog)) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    assert all(t.description for t in tools)


@pytest.mark.anyio
async def test_find_add_complete_and_shop(catalog):
    async with Client(build_server(catalog)) as client:
        found = await client.call_tool(
            "find_cards", {"query": "Junk Dragonlet", "game": "Yu-Gi-Oh!", "set_name": "PHNI"}
        )
        (card,) = found.structured_content["cards"]
        assert card["product_id"] == 536476
        assert card["printings"] == [{"printing": "1st Edition", "market": 0.11, "low": 0.01}]

        await client.call_tool("add_cards", {"cards": [{"product_id": 536476, "quantity": 2}]})

        # game is left out from here on: it defaults to the collection's game.
        done = await client.call_tool("set_completion", {"set_name": "PHNI"})
        assert (done.structured_content["owned"], done.structured_content["total"]) == (1, 7)

        shop = await client.call_tool("shopping_list", {"set_name": "PHNI", "max_price": 1})
        links = shop.structured_content["mass_entry_links"]
        assert links[0].startswith("https://www.tcgplayer.com/massentry?productline=YuGiOh&c=")
        assert shop.structured_content["cards"] == 3


@pytest.mark.anyio
async def test_a_mistake_comes_back_as_a_readable_error(catalog):
    async with Client(build_server(catalog)) as client:
        result = await client.call_tool("set_completion", {"set_name": "Phantom", "game": "ygo"})
    assert result.is_error
    assert "Phantom Darkness" in result.content[0].text


@pytest.mark.anyio
async def test_overview_without_tracked_sets_says_how_to_start(catalog):
    async with Client(build_server(catalog)) as client:
        result = await client.call_tool("set_completion", {})
    assert result.structured_content["tracked_sets"] == []
    assert "track_set" in result.structured_content["hint"]
