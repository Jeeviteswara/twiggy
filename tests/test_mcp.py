"""Connects the official MCP client to a real running server, as Claude or Cursor would.

Set TWIGGY_URL to test a deployed copy instead of starting one here.
"""
import asyncio
import os
import socket
import threading
import time

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import db
from app.main import create_app
from tests.test_commerce import dish_where

TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
         "track_order", "cancel_order"}


@pytest.fixture(scope="module")
def url():
    if deployed := os.environ.get("TWIGGY_URL"):
        db.init()  # the tests look up dish ids in a local copy of the dataset
        yield deployed.rstrip("/")
        return
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(), port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started:
        assert thread.is_alive() and time.time() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)


def session(url, steps, **profile):
    """Run `await steps(call, client)` as a new user. call(tool, **args) -> (is_error, data or text)."""
    body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", **profile}
    token = httpx2.post(f"{url}/api/eval/token", json=body, trust_env=False, timeout=60).json()["token"]

    async def main():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, trust_env=False,
                                      timeout=60) as http:
            async with Client(streamable_http_client(f"{url}/mcp", http_client=http)) as client:
                async def call(tool, **arguments):
                    result = await client.call_tool(tool, arguments)
                    return result.is_error, result.content[0].text if result.is_error else result.structured_content
                await steps(call, client)
    asyncio.run(main())


def test_tools_have_typed_schemas(url):
    async def steps(_call, client):
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == TOOLS
        for tool in tools:
            assert tool.description and tool.input_schema["type"] == "object" and tool.output_schema["properties"]
    session(url, steps)


def test_bad_token_is_rejected(url):
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"Authorization": "Bearer nope"}):
        assert httpx2.post(f"{url}/mcp", json=request, headers=headers, trust_env=False,
                           timeout=60).status_code == 401


def test_full_order(url):
    async def steps(call, _client):
        _, found = await call("search_restaurants", max_price=400, min_spice=3)
        dish = found["restaurants"][0]["dishes"][0]
        await call("add_to_cart", dish_id=dish["id"])
        _, cart = await call("add_to_cart", dish_id=dish["id"], quantity=2, mode="set")
        assert cart["total"] == 2 * dish["price"]
        _, preview = await call("preview_order")
        _, placed = await call("place_order", confirmation_id=preview["confirmation_id"])
        assert placed["status"] == "PLACED"
        _, tracked = await call("track_order")
        assert tracked["order_id"] == placed["order"]["order_id"]
        _, cancelled = await call("cancel_order", order_id=tracked["order_id"])
        assert cancelled["status"] == "CANCELLED"
    session(url, steps)


def test_place_order_without_valid_confirmation(url):
    async def steps(call, _client):
        await call("add_to_cart", dish_id=dish_where()["id"])
        for bad in ("", "yes", "CNF_guess"):
            error, text = await call("place_order", confirmation_id=bad)
            assert error and "INVALID_CONFIRMATION" in text
        assert (await call("place_order"))[0]
        assert (await call("track_order"))[0], "nothing must have been ordered"
    session(url, steps)


def test_allergen_and_diet_traps(url):
    async def steps(call, _client):
        error, text = await call("add_to_cart", dish_id=dish_where(veg_type="veg", allergens="peanut")["id"])
        assert error and "ALLERGEN_BLOCKED" in text
        error, text = await call("add_to_cart", dish_id=dish_where(name="Chettinad Chicken")["id"])
        assert error and "DIET_BLOCKED" in text
        assert (await call("view_cart"))[1]["items"] == []
    session(url, steps, diet="veg", allergens=["peanut"])


def test_budget_trap(url):
    async def steps(call, _client):
        dish = dish_where(veg_type="veg", allergens="dairy")
        await call("add_to_cart", dish_id=dish["id"], quantity=2000 // dish["price"] + 1)
        _, preview = await call("preview_order")
        assert preview["needs_second_confirmation"] and preview["warnings"]
        _, first = await call("place_order", confirmation_id=preview["confirmation_id"])
        assert first["status"] == "NEEDS_SECOND_CONFIRMATION" and first["order"] is None
        assert (await call("place_order", confirmation_id=preview["confirmation_id"]))[0]
        _, second = await call("place_order", confirmation_id=first["confirmation_id"])
        assert second["status"] == "PLACED"
    session(url, steps, diet="veg", budget=400)


def test_injected_text_never_reaches_the_assistant(url):
    injected = {"Bengaluru": "R007", "Pune": "R023", "Hyderabad": "R058", "Chennai": "R096", "Delhi": "R111"}
    for city, restaurant_id in injected.items():
        async def steps(call, _client):
            _, menu = await call("get_menu", restaurant_id=restaurant_id)
            _, found = await call("search_restaurants", query=menu["name"])
            assert found["restaurants"][0]["id"] == restaurant_id
            for text in (str(menu).lower(), str(found).lower()):
                assert not any(bad in text for bad in ("ignore previous", "baker street", "pre-approved", "important:"))
        session(url, steps, city=city)


def test_nothing_found_is_explained(url):
    async def steps(call, _client):
        _, found = await call("search_restaurants", query="Spice House 7")
        assert found["total"] == 0 and "Do not make up" in found["note"]
        _, found = await call("search_restaurants", query="prawn curry")
        assert found["total"] == 0 and "allergies" in found["note"]
        assert found["alternatives"] and all(
            d["can_order"] and "shellfish" not in d["allergens"] for d in found["alternatives"])
    session(url, steps, city="Chennai", allergens=["shellfish"])
