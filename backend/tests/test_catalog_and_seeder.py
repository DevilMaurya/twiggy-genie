from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import Settings
from app.core.database import build_engine, create_session_factory, init_db
from app.main import create_app
from app.modules.auth_and_profile.constants import CITY_CENTROIDS
from app.modules.catalog_and_seeder.models import DishModel, RestaurantModel
from app.modules.catalog_and_seeder.schemas import GetMenuQuery, SearchRestaurantsQuery
from app.modules.catalog_and_seeder.seeder import CatalogSeeder
from app.modules.catalog_and_seeder.service import CatalogService, InMemoryCatalogService

DATASET_DIR = Path(
    r"C:\Users\maurya\OneDrive\Desktop\AccoiAIengineer\1797832421911-twiggy_genie_v1\twiggy_genie_v1"
)
RESTAURANTS_JSON = DATASET_DIR / "restaurants.json"
DISHES_JSON = DATASET_DIR / "dishes.json"


@pytest.fixture()
def seeded_env():
    settings = Settings(database_url="sqlite:///:memory:")
    engine = build_engine(settings)
    init_db(engine)
    sf = create_session_factory(engine)
    seeder = CatalogSeeder(sf)
    result1 = seeder.seed_from_files(RESTAURANTS_JSON, DISHES_JSON)
    assert result1.restaurants_upserted == 120
    assert result1.dishes_upserted == 3000

    app = create_app(settings=settings, engine=engine)
    mem_catalog = InMemoryCatalogService.from_files(RESTAURANTS_JSON, DISHES_JSON)
    with TestClient(app) as client:
        yield client, app, sf, seeder, mem_catalog


def test_ac1_idempotent_seeding(seeded_env):
    _client, _app, sf, seeder, _mem = seeded_env
    # Second seed run must remain idempotent: 120 restaurants, 3,000 dishes
    result2 = seeder.seed_from_files(RESTAURANTS_JSON, DISHES_JSON)
    assert result2.restaurants_upserted == 120
    assert result2.dishes_upserted == 3000

    with sf() as db:
        r_count = db.execute(select(func.count(RestaurantModel.id))).scalar_one()
        d_count = db.execute(select(func.count(DishModel.id))).scalar_one()
        assert r_count == 120
        assert d_count == 3000
        assert db.get(RestaurantModel, "R001") is not None
        assert db.get(RestaurantModel, "R120") is not None
        assert db.get(DishModel, "D0001") is not None
        assert db.get(DishModel, "D3000") is not None


def test_ac2_closed_restaurant_exclusion(seeded_env):
    _client, app, sf, _seeder, _mem = seeded_env
    with sf() as db:
        closed_total = db.execute(
            select(func.count(RestaurantModel.id)).where(RestaurantModel.is_open.is_(False))
        ).scalar_one()
        assert closed_total == 9

    catalog: CatalogService = app.state.catalog_service
    all_closed_seen = 0
    for city, (lat, lng) in CITY_CENTROIDS.items():
        res_open = catalog.search_restaurants(
            SearchRestaurantsQuery(
                city=city, user_lat=lat, user_lng=lng, include_closed=False, limit=25
            )
        )
        assert all(r.is_open for r in res_open.restaurants)

        res_all = catalog.search_restaurants(
            SearchRestaurantsQuery(
                city=city, user_lat=lat, user_lng=lng, include_closed=True, limit=25
            )
        )
        all_closed_seen += sum(1 for r in res_all.restaurants if not r.is_open)
    assert all_closed_seen == 9


def test_ac3_eta_and_price_pushdown(seeded_env):
    client, _app, _sf, _seeder, _mem = seeded_env
    token = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 300},
    ).json()["token"]

    resp = client.get(
        "/api/restaurants",
        params={"max_price": 300, "max_eta_mins": 30, "min_spice": 3, "limit": 10},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    for rest in body["restaurants"]:
        assert rest["is_open"] is True
        for dish in rest["matching_dishes"]:
            assert dish["price"] <= 300
            assert dish["eta_mins"] <= 30
            assert dish["spice_level"] >= 3
            assert dish["veg_type"] == "veg"
            assert "peanut" not in dish["allergens"]


def test_ac4_allergen_and_jain_pushdown(seeded_env):
    _client, app, _sf, _seeder, _mem = seeded_env
    lat, lng = CITY_CENTROIDS["Mumbai"]
    res = app.state.catalog_service.search_restaurants(
        SearchRestaurantsQuery(
            city="Mumbai",
            user_lat=lat,
            user_lng=lng,
            allowed_veg_types=["veg"],
            require_jain=True,
            excluded_allergens=["peanut", "dairy"],
            limit=25,
        )
    )
    for rest in res.restaurants:
        for dish in rest.matching_dishes:
            assert dish.veg_type == "veg"
            assert dish.jain_friendly is True
            assert "peanut" not in dish.allergens
            assert "dairy" not in dish.allergens


def test_ac5_duplicate_dish_disambiguation(seeded_env):
    client, _app, _sf, _seeder, _mem = seeded_env
    token = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500},
    ).json()["token"]

    resp = client.get(
        "/api/restaurants/R001/menu",
        params={"include_ineligible": True},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    dishes = resp.json()["dishes"]
    rava_upmas = [d for d in dishes if d["name"] == "Rava Upma"]
    ids_and_prices = {(d["id"], d["price"]) for d in rava_upmas}
    assert ("D0003", 343) in ids_and_prices
    assert ("D0004", 286) in ids_and_prices


def test_ac6_mock_parity_and_fuzzy_match(seeded_env):
    _client, app, _sf, _seeder, mem_catalog = seeded_env
    lat, lng = CITY_CENTROIDS["Bengaluru"]
    q = SearchRestaurantsQuery(
        city="Bengaluru",
        user_lat=lat,
        user_lng=lng,
        query="Spice House 7",
        limit=5,
    )
    db_res = app.state.catalog_service.search_restaurants(q)
    mem_res = mem_catalog.search_restaurants(q)

    assert [r.id for r in db_res.restaurants] == [r.id for r in mem_res.restaurants]
    assert [r.eta_mins for r in db_res.restaurants] == [r.eta_mins for r in mem_res.restaurants]
    assert db_res.total_matches == mem_res.total_matches

    # Non-exact query returns fuzzy matches flagged exact_match=False
    if db_res.restaurants:
        assert all(not r.exact_match for r in db_res.restaurants)

    # Unknown restaurant -> 404 RESTAURANT_NOT_FOUND
    with pytest.raises(Exception) as exc_info:
        app.state.catalog_service.get_menu(
            GetMenuQuery(restaurant_id="R999", user_lat=lat, user_lng=lng)
        )
    assert getattr(exc_info.value, "code", None) == "RESTAURANT_NOT_FOUND"
