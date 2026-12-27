from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.core.config import Settings
from app.core.database import build_engine, create_session_factory, init_db
from app.main import create_app
from app.modules.auth_and_profile.schemas import EvalTokenRequest
from app.modules.cart_and_order_core.models import OrderEventModel, OrderModel
from app.modules.cart_and_order_core.schemas import MutateCartInput, PlaceOrderInput
from app.modules.catalog_and_seeder.seeder import CatalogSeeder
from app.modules.order_simulator_and_events.service import OrderSimulatorService

DATASET_DIR = Path(
    r"C:\Users\maurya\OneDrive\Desktop\AccoiAIengineer\1797832421911-twiggy_genie_v1\twiggy_genie_v1"
)
RESTAURANTS_JSON = DATASET_DIR / "restaurants.json"
DISHES_JSON = DATASET_DIR / "dishes.json"


@pytest.fixture()
def sim_env(tmp_path):
    db_file = tmp_path / "sim_test.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        simulator_step_ms=60_000,  # manual deterministic stepping unless overridden
    )
    engine = build_engine(settings)
    init_db(engine)
    sf = create_session_factory(engine)
    CatalogSeeder(sf).seed_from_files(RESTAURANTS_JSON, DISHES_JSON)
    app = create_app(settings=settings, engine=engine)
    with TestClient(app) as client:
        yield client, app, sf


def _place_order(app, diet="veg"):
    token, user = app.state.auth_service.provision_eval_user(
        EvalTokenRequest(diet=diet, allergens=[], city="Bengaluru", budget=500)
    )
    app.state.cart_order_service.mutate_cart(
        user, MutateCartInput(dish_id="D0001", quantity=1)
    )
    prev = app.state.cart_order_service.preview_order(user)
    placed = app.state.cart_order_service.place_order(
        user, PlaceOrderInput(confirmation_id=prev.confirmation_id)
    )
    return token, user, placed


def test_ac1_full_lifecycle_progression(sim_env):
    _client, app, sf = sim_env
    sim: OrderSimulatorService = app.state.order_simulator
    _token, _user, placed = _place_order(app)

    expected = ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    seen_etas = []
    for st in expected:
        ev = sim.advance_once_for_test(placed.order_id)
        assert ev is not None
        assert ev.status == st
        seen_etas.append(ev.eta_remaining_mins)

    # Monotonically decreasing ETA to 0
    assert seen_etas == sorted(seen_etas, reverse=True)
    assert seen_etas[-1] == 0

    # Advancing terminal order is a no-op
    assert sim.advance_once_for_test(placed.order_id) is None

    with sf() as db:
        statuses = [
            e.status
            for e in db.execute(
                select(OrderEventModel)
                .where(OrderEventModel.order_id == placed.order_id)
                .order_by(OrderEventModel.id.asc())
            )
            .scalars()
            .all()
        ]
    assert statuses == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def test_ac2_and_ac3_cancel_halts_progression(sim_env):
    _client, app, _sf = sim_env
    sim: OrderSimulatorService = app.state.order_simulator
    _token, user, placed = _place_order(app)

    ev1 = sim.advance_once_for_test(placed.order_id)
    assert ev1 is not None and ev1.status == "ACCEPTED"

    cancelled = app.state.cart_order_service.cancel_order(user, placed.order_id)
    assert cancelled.status == "CANCELLED"

    # Subsequent tick must never overwrite CANCELLED
    assert sim.advance_once_for_test(placed.order_id) is None
    tracked = app.state.cart_order_service.track_order(user, placed.order_id)
    assert tracked.status == "CANCELLED"


def test_ac4_sse_stream_and_last_event_id_replay(sim_env):
    client, app, _sf = sim_env
    sim: OrderSimulatorService = app.state.order_simulator
    token, _user, placed = _place_order(app)

    # Advance to DELIVERED so SSE replays and closes cleanly with stream_end
    for _ in range(4):
        sim.advance_once_for_test(placed.order_id)

    # Replay all events after event_id=2 (should yield 3, 4, 5 -> PREPARING, OUT_FOR_DELIVERY, DELIVERED)
    with client.stream(
        "GET",
        f"/api/orders/{placed.order_id}/stream",
        headers={"Authorization": f"Bearer {token}", "Last-Event-ID": "2"},
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        body = "".join(resp.iter_text())

    statuses = []
    for block in body.strip().split("\n\n"):
        if "event: order_status" in block:
            for line in block.splitlines():
                if line.startswith("data: "):
                    statuses.append(json.loads(line[6:])["status"])
    assert statuses == ["PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    assert "event: stream_end" in body


def test_ac5_restart_recovery_advances_in_flight_order(tmp_path):
    db_file = tmp_path / "recovery.db"
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        simulator_step_ms=40,
    )
    engine = build_engine(settings)
    init_db(engine)
    sf = create_session_factory(engine)
    CatalogSeeder(sf).seed_from_files(RESTAURANTS_JSON, DISHES_JSON)
    app = create_app(settings=settings, engine=engine)

    with TestClient(app):
        _tok, user, placed = _place_order(app)
        with sf() as db:
            db.execute(
                update(OrderModel)
                .where(OrderModel.id == placed.order_id)
                .values(status="PREPARING")
            )
            db.commit()
        app.state.order_simulator.stop()
        app.state.order_simulator.start()

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            cur = app.state.cart_order_service.track_order(user, placed.order_id).status
            if cur == "DELIVERED":
                break
            time.sleep(0.03)
        assert app.state.cart_order_service.track_order(user, placed.order_id).status == "DELIVERED"


def test_ac6_idor_isolation_and_cleanup(sim_env):
    client, app, _sf = sim_env
    sim: OrderSimulatorService = app.state.order_simulator
    _tok_a, _user_a, placed_a = _place_order(app)
    tok_b, _user_b = app.state.auth_service.provision_eval_user(
        EvalTokenRequest(diet="veg", allergens=[], city="Bengaluru", budget=500)
    )

    resp = client.get(
        f"/api/orders/{placed_a.order_id}/stream",
        headers={"Authorization": f"Bearer {tok_b}"},
    )
    assert resp.status_code == 404
    assert resp.json()["error_code"] == "ORDER_NOT_FOUND"
    assert sim.subscriber_count == 0
