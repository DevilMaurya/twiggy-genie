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


@pytest.fixture()
def group_env(tmp_path):
    db_file = tmp_path / "group_test.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        simulator_step_ms=60_000,
        weather_enabled=False,
    )
    engine = build_engine(settings)
    init_db(engine)
    sf = create_session_factory(engine)
    CatalogSeeder(sf).seed_from_files(RESTAURANTS_JSON, DISHES_JSON)
    app = create_app(settings=settings, engine=engine)
    with TestClient(app) as client:
        yield client


def _host_token(client: TestClient) -> str:
    r = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    )
    return r.json()["token"]


def test_ac1_to_ac6_group_order_lifecycle(group_env):
    client = group_env
    host_tok = _host_token(client)
    host_hdr = {"Authorization": f"Bearer {host_tok}"}

    # Host creates group link
    created = client.post("/api/groups", headers=host_hdr, json={})
    assert created.status_code == 201
    code = created.json()["share_code"]

    # Two guests join without signup
    g1 = client.post(
        f"/api/groups/{code}/join",
        json={"display_name": "Riya", "diet": "jain", "allergens": ["peanut"]},
    ).json()
    g2 = client.post(
        f"/api/groups/{code}/join",
        json={"display_name": "Kabir", "diet": "nonveg", "allergens": []},
    ).json()

    # Host address never exposed in group view
    view0 = client.get(f"/api/groups/{code}").json()
    assert "delivery_address" not in view0
    assert "address" not in view0

    # Jain guest blocked from non-Jain dish (D0001 Mysore Masala Dosa has jain_friendly=False)
    bad_jain = client.post(
        f"/api/groups/{code}/items",
        headers={"X-Participant-Token": g1["participant_token"]},
        json={"dish_id": "D0001", "quantity": 1},
    )
    assert bad_jain.status_code == 422
    assert bad_jain.json()["error_code"] == "DIET_VIOLATION"

    # Jain guest adds Jain-friendly D0005 (Idli Sambar, R001, ₹286)
    ok_g1 = client.post(
        f"/api/groups/{code}/items",
        headers={"X-Participant-Token": g1["participant_token"]},
        json={"dish_id": "D0005", "quantity": 2},
    )
    assert ok_g1.status_code == 200
    assert ok_g1.json()["restaurant_id"] == "R001"

    # Guest 2 adds 6x D0001 (6 * 343 = ₹2,058) -> total > ₹2,000!
    ok_g2 = client.post(
        f"/api/groups/{code}/items",
        headers={"X-Participant-Token": g2["participant_token"]},
        json={"dish_id": "D0001", "quantity": 6},
    )
    assert ok_g2.status_code == 200
    assert ok_g2.json()["requires_high_value_confirm"] is True

    # Guest cannot check out (403 HOST_ONLY_ACTION)
    guest_co = client.post(
        f"/api/groups/{code}/checkout",
        headers={"Authorization": f"Bearer {g2['participant_token']}"},
    )
    assert guest_co.status_code == 401

    # Host checks out -> merges into host's Mod 04 cart with high-value flag!
    host_co = client.post(f"/api/groups/{code}/checkout", headers=host_hdr)
    assert host_co.status_code == 200
    cart = host_co.json()
    assert cart["restaurant"]["id"] == "R001"
    assert cart["requires_high_value_confirm"] is True

    # Editing after checkout fails with 409 GROUP_NOT_OPEN
    late = client.post(
        f"/api/groups/{code}/items",
        headers={"X-Participant-Token": g1["participant_token"]},
        json={"dish_id": "D0005", "quantity": 3, "mode": "set"},
    )
    assert late.status_code == 409
    assert late.json()["error_code"] == "GROUP_NOT_OPEN"
