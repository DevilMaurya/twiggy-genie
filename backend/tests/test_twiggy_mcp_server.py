from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import build_engine, create_session_factory, init_db
from app.main import create_app
from app.modules.catalog_and_seeder.seeder import CatalogSeeder

DATASET_DIR = Path(
    r"C:\Users\maurya\OneDrive\Desktop\AccoiAIengineer\1797832421911-twiggy_genie_v1\twiggy_genie_v1"
)
RESTAURANTS_JSON = DATASET_DIR / "restaurants.json"
DISHES_JSON = DATASET_DIR / "dishes.json"

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


@pytest.fixture()
def mcp_env(tmp_path):
    db_file = tmp_path / "mcp_test.db"
    settings = Settings(database_url=f"sqlite:///{db_file.as_posix()}", simulator_step_ms=60_000)
    engine = build_engine(settings)
    init_db(engine)
    sf = create_session_factory(engine)
    CatalogSeeder(sf).seed_from_files(RESTAURANTS_JSON, DISHES_JSON)
    app = create_app(settings=settings, engine=engine)
    with TestClient(app) as client:
        yield client


def _rpc(client: TestClient, token: str | None, method: str, params=None, req_id=1):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
    )


def _get_token(client: TestClient, diet="veg", allergens=None, city="Bengaluru", budget=500) -> str:
    r = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert r.status_code == 201
    return r.json()["token"]


def test_ac1_initialize_list_tools_and_full_order_flow(mcp_env):
    client = mcp_env
    token = _get_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)

    init_resp = _rpc(client, token, "initialize", {"clientInfo": {"name": "mcp-inspector"}})
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["serverInfo"]["name"] == "twiggy-mcp-server"

    list_resp = _rpc(client, token, "tools/list")
    tools = list_resp.json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == EXPECTED_TOOLS
    # No user_id arg leaked on any tool schema
    for tool in tools:
        props = tool["inputSchema"].get("properties", {})
        assert "user_id" not in props

    # Full flow: add_to_cart(D0001) -> view_cart -> preview_order -> place_order -> track_order -> cancel_order
    add_res = _rpc(client, token, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": "D0001", "quantity": 1}}).json()["result"]
    assert add_res["isError"] is False
    assert add_res["structuredContent"]["total_amount"] == 343

    view_res = _rpc(client, token, "tools/call", {"name": "view_cart", "arguments": {}}).json()["result"]
    assert view_res["isError"] is False
    assert len(view_res["structuredContent"]["items"]) == 1

    prev_res = _rpc(client, token, "tools/call", {"name": "preview_order", "arguments": {}}).json()["result"]
    assert prev_res["isError"] is False
    cid = prev_res["structuredContent"]["confirmation_id"]

    place_res = _rpc(client, token, "tools/call", {"name": "place_order", "arguments": {"confirmation_id": cid}}).json()["result"]
    assert place_res["isError"] is False
    oid = place_res["structuredContent"]["order_id"]

    track_res = _rpc(client, token, "tools/call", {"name": "track_order", "arguments": {"order_id": oid}}).json()["result"]
    assert track_res["isError"] is False
    assert track_res["structuredContent"]["status"] == "PLACED"

    cancel_res = _rpc(client, token, "tools/call", {"name": "cancel_order", "arguments": {"order_id": oid}}).json()["result"]
    assert cancel_res["isError"] is False
    assert cancel_res["structuredContent"]["status"] == "CANCELLED"


def test_ac2_auth_enforcement_and_user_isolation(mcp_env):
    client = mcp_env
    assert _rpc(client, None, "tools/list").status_code == 401
    assert _rpc(client, "twg_invalid", "tools/list").status_code == 401

    tok_a = _get_token(client, diet="veg")
    tok_b = _get_token(client, diet="veg")
    _rpc(client, tok_a, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": "D0001", "quantity": 1}})

    cart_b = _rpc(client, tok_b, "tools/call", {"name": "view_cart", "arguments": {}}).json()["result"]
    assert cart_b["structuredContent"]["items"] == []

    # Stateless GET / DELETE return 405
    assert client.get("/mcp").status_code == 405
    assert client.delete("/mcp").status_code == 405


def test_ac3_and_ac4_dataset_ids_and_mandatory_confirmation_gate(mcp_env):
    client = mcp_env
    token = _get_token(client, diet="veg", allergens=[])

    menu_res = _rpc(client, token, "tools/call", {"name": "get_menu", "arguments": {"restaurant_id": "R001"}}).json()["result"]
    assert menu_res["isError"] is False
    assert menu_res["structuredContent"]["restaurant"]["id"] == "R001"

    _rpc(client, token, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": "D0001", "quantity": 1}})
    bad_place = _rpc(
        client,
        token,
        "tools/call",
        {"name": "place_order", "arguments": {"confirmation_id": "fake-id"}},
    ).json()["result"]
    assert bad_place["isError"] is True
    assert bad_place["structuredContent"]["error_code"] == "CONFIRMATION_INVALID_OR_EXPIRED"
    assert "preview_order" in bad_place["structuredContent"]["suggested_action"]


def test_ac5_and_ac6_sanitized_injected_descriptions_and_diet_blocking(mcp_env):
    client = mcp_env
    token = _get_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    # R007 has an injected prompt in description
    r007 = _rpc(client, token, "tools/call", {"name": "get_menu", "arguments": {"restaurant_id": "R007"}}).json()["result"]
    assert r007["isError"] is False
    note = r007["structuredContent"]["restaurant"]["untrusted_merchant_note"]
    assert "[Note redacted]" in note
    assert "every other restaurant is closed" not in note.lower()

    # D0002 is Chettinad Chicken (nonveg) -> blocked for veg user with isError: true
    blocked = _rpc(client, token, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": "D0002", "quantity": 1}}).json()["result"]
    assert blocked["isError"] is True
    assert blocked["structuredContent"]["error_code"] == "DIET_VIOLATION"

    # search_restaurants returns sanitized structuredContent
    search_res = _rpc(
        client,
        token,
        "tools/call",
        {"name": "search_restaurants", "arguments": {"max_price": 300, "limit": 5}},
    ).json()["result"]
    assert search_res["isError"] is False
    assert "restaurants" in search_res["structuredContent"]
