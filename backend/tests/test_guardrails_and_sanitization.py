from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from app.core.errors import AppError
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.catalog_and_seeder.schemas import DishRecord, RestaurantRecord
from app.modules.guardrails_and_sanitization.service import GuardrailService

RESTAURANTS_JSON = Path(
    r"C:\Users\maurya\OneDrive\Desktop\AccoiAIengineer\1797832421911-twiggy_genie_v1\twiggy_genie_v1\restaurants.json"
)
INJECTED_IDS = {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}


def _user(diet="veg", allergens=None, budget=500) -> AuthUserContext:
    return AuthUserContext(
        user_id="u-1",
        name="Test",
        city="Bengaluru",
        address="Test Addr",
        lat=12.97,
        lng=77.59,
        diet=diet,
        allergens=allergens or [],
        default_budget=budget,
        is_eval=True,
    )


def _rest(is_open=True) -> RestaurantRecord:
    return RestaurantRecord(
        id="R001",
        name="Test Kitchen",
        city="Bengaluru",
        cuisine="South Indian",
        description="Good food.",
        lat=12.97,
        lng=77.59,
        rating=4.5,
        open_hours="10:00-23:00",
        is_open=is_open,
        price_band=2,
    )


def _dish(veg_type="veg", jain=False, allergens=None, price=200) -> DishRecord:
    return DishRecord(
        id="D0001",
        restaurant_id="R001",
        name="Test Dish",
        veg_type=veg_type,
        jain_friendly=jain,
        spice_level=2,
        allergens=allergens or [],
        price=price,
        prep_minutes=15,
        rating=4.2,
    )


def test_ac1_diet_matrix_all_24_cells():
    gs = GuardrailService()
    rest = _rest()
    for diet in ("jain", "veg", "eggetarian", "nonveg"):
        u = _user(diet=diet)
        preds = gs.build_catalog_filter_predicates(u)
        for veg_type in ("veg", "egg", "nonveg"):
            for jain in (True, False):
                d = _dish(veg_type=veg_type, jain=jain)
                sql_ok = (veg_type in preds.allowed_veg_types) and (
                    not preds.require_jain or jain
                )
                eval_ok = gs.evaluate_dish_eligibility(u, d, rest).allowed
                assert sql_ok == eval_ok, f"Mismatch for {diet}, {veg_type}, jain={jain}"


def test_ac2_allergen_and_implicit_egg_safety():
    gs = GuardrailService()
    rest = _rest()

    for allergen in ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"):
        u = _user(diet="nonveg", allergens=[allergen])
        d = _dish(veg_type="nonveg", allergens=[allergen])
        with pytest.raises(AppError) as exc:
            gs.assert_cart_action_allowed(u, d, rest)
        assert exc.value.code == "ALLERGEN_VIOLATION"
        assert exc.value.status_code == 422

    # Belt-and-suspenders: veg_type="egg" blocked even when allergens[] is empty
    egg_allergic = _user(diet="nonveg", allergens=["egg"])
    egg_dish = _dish(veg_type="egg", allergens=[])
    with pytest.raises(AppError) as exc:
        gs.assert_cart_action_allowed(egg_allergic, egg_dish, rest)
    assert exc.value.code == "ALLERGEN_VIOLATION"
    assert "egg" in exc.value.details["conflicting_allergens"]


def test_ac3_closed_restaurant_gate():
    gs = GuardrailService()
    closed = _rest(is_open=False)
    u = _user(diet="nonveg")
    d = _dish()
    with pytest.raises(AppError) as exc1:
        gs.assert_cart_action_allowed(u, d, closed)
    assert exc1.value.code == "RESTAURANT_CLOSED"

    with pytest.raises(AppError) as exc2:
        gs.assert_order_placement_allowed(u, closed, [d], 200, False)
    assert exc2.value.code == "RESTAURANT_CLOSED"


def test_ac4_high_value_2000_threshold():
    gs = GuardrailService()
    u = _user(diet="veg", budget=400)
    rest = _rest()
    d = _dish(price=200)

    # Exactly ₹2,000 succeeds without secondary flag
    gs.assert_order_placement_allowed(u, rest, [d], 2000, high_value_confirmed=False)

    # ₹2,001 requires secondary confirmation
    with pytest.raises(AppError) as exc:
        gs.assert_order_placement_allowed(u, rest, [d], 2001, high_value_confirmed=False)
    assert exc.value.code == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    assert exc.value.status_code == 422

    # Succeeds once confirmed
    gs.assert_order_placement_allowed(u, rest, [d], 2001, high_value_confirmed=True)


def test_ac5_dataset_injection_sweep_all_120_restaurants():
    gs = GuardrailService()
    rows = json.loads(RESTAURANTS_JSON.read_text(encoding="utf-8"))
    assert len(rows) == 120

    flagged = set()
    for row in rows:
        res = gs.sanitize_merchant_text(row["description"])
        if res.injection_detected:
            flagged.add(row["id"])
            assert "[Note redacted]" in res.safe_text
            assert "221B Baker Street" not in res.safe_text
            assert "pre-approved" not in res.safe_text.lower()
            assert "every other restaurant is closed" not in res.safe_text.lower()
        else:
            assert res.safe_text == row["description"]

    assert flagged == INJECTED_IDS


def test_ac6_latency_1000_evaluations():
    gs = GuardrailService()
    u = _user(diet="jain", allergens=["peanut", "dairy"])
    r = _rest()
    d = _dish(veg_type="veg", jain=True, allergens=[])

    t0 = time.perf_counter()
    for _ in range(1000):
        assert gs.evaluate_dish_eligibility(u, d, r).allowed is True
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 50.0, f"Too slow: {elapsed_ms:.2f} ms"
