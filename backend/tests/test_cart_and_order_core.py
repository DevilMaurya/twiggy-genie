from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.core.config import Settings
from app.core.database import build_engine, create_session_factory, init_db
from app.core.errors import AppError
from app.main import create_app
from app.modules.auth_and_profile.schemas import EvalTokenRequest
from app.modules.cart_and_order_core.models import OrderModel
from app.modules.cart_and_order_core.schemas import MutateCartInput, PlaceOrderInput
from app.modules.cart_and_order_core.service import (
    CartOrderService,
    InMemoryCartOrderService,
)
from app.modules.catalog_and_seeder.seeder import CatalogSeeder
from app.modules.catalog_and_seeder.service import InMemoryCatalogService
from app.modules.guardrails_and_sanitization.service import GuardrailService

DATASET_DIR = Path(
    r"C:\Users\maurya\OneDrive\Desktop\AccoiAIengineer\1797832421911-twiggy_genie_v1\twiggy_genie_v1"
)
RESTAURANTS_JSON = DATASET_DIR / "restaurants.json"
DISHES_JSON = DATASET_DIR / "dishes.json"


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self._current = start

    def now(self) -> datetime:
        return self._current

    def advance(self, delta: timedelta) -> None:
        self._current += delta


@pytest.fixture()
def env(tmp_path):
    db_file = tmp_path / "cart_test.db"
    clock = FakeClock(datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc))
    settings = Settings(database_url=f"sqlite:///{db_file.as_posix()}")
    engine = build_engine(settings)
    init_db(engine)
    sf = create_session_factory(engine)
    CatalogSeeder(sf).seed_from_files(RESTAURANTS_JSON, DISHES_JSON)
    app = create_app(settings=settings, engine=engine, clock=clock)
    with TestClient(app) as client:
        yield client, app, sf, clock


def _user(app, diet="nonveg", allergens=None, city="Bengaluru", budget=500):
    _tok, ctx = app.state.auth_service.provision_eval_user(
        EvalTokenRequest(diet=diet, allergens=allergens or [], city=city, budget=budget)
    )
    return ctx


def _find_dish_for_restaurant(catalog, rest_id, *, veg_type="veg", min_price=1):
    menu = catalog.get_menu(
        __import__(
            "app.modules.catalog_and_seeder.schemas", fromlist=["GetMenuQuery"]
        ).GetMenuQuery(
            restaurant_id=rest_id, user_lat=12.97, user_lng=77.59, include_ineligible=True
        )
    )
    for d in menu.dishes:
        if d.veg_type == veg_type and d.price >= min_price:
            return d
    raise AssertionError("No matching dish found")


def test_ac1_cart_mutations_and_single_restaurant_rule(env):
    _client, app, _sf, _clock = env
    svc: CartOrderService = app.state.cart_order_service
    user = _user(app, diet="veg")

    # D0001 is Mysore Masala Dosa at R001 (veg, no allergens, ₹343)
    c1 = svc.mutate_cart(user, MutateCartInput(dish_id="D0001", quantity=1, mode="add"))
    assert c1.total_amount == 343
    assert c1.items[0].quantity == 1

    c2 = svc.mutate_cart(user, MutateCartInput(dish_id="D0001", quantity=2, mode="set"))
    assert c2.items[0].quantity == 2
    assert c2.total_amount == 686

    # Pick an open restaurant other than R001
    other_rest = next(
        r for r in [app.state.catalog_service.get_restaurant_by_id(f"R{i:03d}") for i in range(2, 30)]
        if r and r.is_open
    )
    other_dish = _find_dish_for_restaurant(app.state.catalog_service, other_rest.id, veg_type="veg")

    with pytest.raises(AppError) as exc:
        svc.mutate_cart(user, MutateCartInput(dish_id=other_dish.id, quantity=1))
    assert exc.value.code == "DIFFERENT_RESTAURANT"
    assert exc.value.status_code == 409

    # replace_cart=True switches cleanly
    c3 = svc.mutate_cart(
        user, MutateCartInput(dish_id=other_dish.id, quantity=1, replace_cart=True)
    )
    assert c3.restaurant is not None
    assert c3.restaurant.id == other_rest.id
    assert len(c3.items) == 1

    # remove empties cart
    c4 = svc.mutate_cart(user, MutateCartInput(dish_id=other_dish.id, quantity=0, mode="remove"))
    assert c4.restaurant is None
    assert c4.items == []


def test_ac2_mandatory_preview_and_expiry_gate(env):
    _client, app, _sf, clock = env
    svc: CartOrderService = app.state.cart_order_service
    user = _user(app, diet="veg")
    svc.mutate_cart(user, MutateCartInput(dish_id="D0001", quantity=1))

    # Fabricated confirmation_id fails
    with pytest.raises(AppError) as exc:
        svc.place_order(user, PlaceOrderInput(confirmation_id="00000000-0000-0000-0000-000000000000"))
    assert exc.value.code == "CONFIRMATION_INVALID_OR_EXPIRED"

    # Expired (>10 min) confirmation_id fails
    preview = svc.preview_order(user)
    clock.advance(timedelta(minutes=11))
    with pytest.raises(AppError) as exc2:
        svc.place_order(user, PlaceOrderInput(confirmation_id=preview.confirmation_id))
    assert exc2.value.code == "CONFIRMATION_INVALID_OR_EXPIRED"


def test_ac3_cart_hash_tamper_detection(env):
    _client, app, _sf, _clock = env
    svc: CartOrderService = app.state.cart_order_service
    user = _user(app, diet="veg")
    svc.mutate_cart(user, MutateCartInput(dish_id="D0001", quantity=1))
    preview = svc.preview_order(user)

    # Mutate cart after preview -> old confirmation_id must fail
    svc.mutate_cart(user, MutateCartInput(dish_id="D0001", quantity=2, mode="set"))
    with pytest.raises(AppError) as exc:
        svc.place_order(user, PlaceOrderInput(confirmation_id=preview.confirmation_id))
    assert exc.value.code == "CONFIRMATION_INVALID_OR_EXPIRED"


def test_ac4_concurrent_place_order_race(env):
    _client, app, _sf, _clock = env
    svc: CartOrderService = app.state.cart_order_service
    user = _user(app, diet="veg")
    svc.mutate_cart(user, MutateCartInput(dish_id="D0001", quantity=1))
    preview = svc.preview_order(user)

    def _try_place(_idx: int):
        try:
            return ("ok", svc.place_order(user, PlaceOrderInput(confirmation_id=preview.confirmation_id)))
        except AppError as err:
            return ("err", err.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_try_place, range(2)))

    oks = [r for r in results if r[0] == "ok"]
    errs = [r for r in results if r[0] == "err"]
    assert len(oks) == 1
    assert len(errs) == 1
    assert errs[0][1] == "CONFIRMATION_INVALID_OR_EXPIRED"


def test_ac5_high_value_2000_gate(env):
    _client, app, _sf, _clock = env
    svc: CartOrderService = app.state.cart_order_service
    user = _user(app, diet="veg")
    # 7 * 343 = ₹2,401 (> ₹2,000)
    svc.mutate_cart(user, MutateCartInput(dish_id="D0001", quantity=7, mode="set"))
    preview = svc.preview_order(user)
    assert preview.total_amount == 2401
    assert preview.requires_high_value_confirm is True

    with pytest.raises(AppError) as exc:
        svc.place_order(
            user, PlaceOrderInput(confirmation_id=preview.confirmation_id, high_value_confirmed=False)
        )
    assert exc.value.code == "HIGH_VALUE_CONFIRMATION_REQUIRED"

    placed = svc.place_order(
        user, PlaceOrderInput(confirmation_id=preview.confirmation_id, high_value_confirmed=True)
    )
    assert placed.status == "PLACED"
    assert placed.total_amount == 2401


def test_ac6_cancel_policy_and_idor_isolation(env):
    _client, app, sf, _clock = env
    svc: CartOrderService = app.state.cart_order_service
    user_a = _user(app, diet="veg")
    user_b = _user(app, diet="veg")

    svc.mutate_cart(user_a, MutateCartInput(dish_id="D0001", quantity=1))
    prev_a = svc.preview_order(user_a)
    ord_a = svc.place_order(user_a, PlaceOrderInput(confirmation_id=prev_a.confirmation_id))

    # User B cannot track or cancel User A's order
    with pytest.raises(AppError) as exc_idor:
        svc.track_order(user_b, ord_a.order_id)
    assert exc_idor.value.code == "ORDER_NOT_FOUND"

    # Cancel in PLACED succeeds
    cancelled = svc.cancel_order(user_a, ord_a.order_id)
    assert cancelled.status == "CANCELLED"

    # Second order moved to PREPARING cannot be cancelled
    svc.mutate_cart(user_a, MutateCartInput(dish_id="D0001", quantity=1))
    prev_a2 = svc.preview_order(user_a)
    ord_a2 = svc.place_order(user_a, PlaceOrderInput(confirmation_id=prev_a2.confirmation_id))
    with sf() as db:
        db.execute(
            update(OrderModel).where(OrderModel.id == ord_a2.order_id).values(status="PREPARING")
        )
        db.commit()
    with pytest.raises(AppError) as exc_cancel:
        svc.cancel_order(user_a, ord_a2.order_id)
    assert exc_cancel.value.code == "CANNOT_CANCEL_ORDER"


def test_ac7_v2_replace_cart_with_items_and_in_memory_mock(env):
    _client, app, _sf, _clock = env
    svc: CartOrderService = app.state.cart_order_service
    host = _user(app, diet="veg")

    # Closed restaurant rejected
    closed_rest = next(
        r for r in [app.state.catalog_service.get_restaurant_by_id(f"R{i:03d}") for i in range(1, 121)]
        if r and not r.is_open
    )
    with pytest.raises(AppError) as exc_closed:
        svc.replace_cart_with_items(host, closed_rest.id, [("D0001", 1)])
    assert exc_closed.value.code == "RESTAURANT_CLOSED"

    # Valid group handoff exceeding ₹2,000 triggers high-value flag
    cart = svc.replace_cart_with_items(host, "R001", [("D0001", 4), ("D0001", 3)])
    assert cart.restaurant is not None and cart.restaurant.id == "R001"
    assert cart.items[0].quantity == 7
    assert cart.requires_high_value_confirm is True

    # InMemoryCartOrderService works cleanly without DB
    mem_cat = InMemoryCatalogService.from_files(RESTAURANTS_JSON, DISHES_JSON)
    mem_svc = InMemoryCartOrderService(mem_cat, GuardrailService())
    mem_cart = mem_svc.mutate_cart(host, MutateCartInput(dish_id="D0001", quantity=1))
    assert mem_cart.total_amount == 343
