from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import AppError
from app.modules.catalog_and_seeder.models import DishModel, RestaurantModel
from app.modules.catalog_and_seeder.schemas import DishRecord, RestaurantRecord, SeedResult


class ICatalogSeeder(Protocol):
    def seed_from_files(self, restaurants_path: str | Path, dishes_path: str | Path) -> SeedResult: ...


class CatalogSeeder:
    """Idempotent transactional seeder preserving exact IDs (R001-R120, D0001-D3000)."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def seed_from_files(self, restaurants_path: str | Path, dishes_path: str | Path) -> SeedResult:
        t0 = time.perf_counter()
        r_path = Path(restaurants_path)
        d_path = Path(dishes_path)
        if not r_path.is_file() or not d_path.is_file():
            raise AppError(
                code="CATALOG_SEED_INVALID",
                message="Dataset JSON files not found.",
                status_code=500,
                details={"restaurants_path": str(r_path), "dishes_path": str(d_path)},
            )

        try:
            raw_restaurants = json.loads(r_path.read_text(encoding="utf-8"))
            raw_dishes = json.loads(d_path.read_text(encoding="utf-8"))
            restaurants = [RestaurantRecord.model_validate(item) for item in raw_restaurants]
            dishes = [DishRecord.model_validate(item) for item in raw_dishes]
        except (json.JSONDecodeError, ValidationError, TypeError) as exc:
            raise AppError(
                code="CATALOG_SEED_INVALID",
                message=f"Catalog seed validation failed: {exc}",
                status_code=500,
            ) from exc

        rest_ids = {r.id for r in restaurants}
        min_prep_by_rest: dict[str, int] = {}
        for dish in dishes:
            if dish.restaurant_id not in rest_ids:
                raise AppError(
                    code="CATALOG_SEED_INVALID",
                    message=f"Dish {dish.id} references unknown restaurant_id {dish.restaurant_id}.",
                    status_code=500,
                )
            prev = min_prep_by_rest.get(dish.restaurant_id)
            if prev is None or dish.prep_minutes < prev:
                min_prep_by_rest[dish.restaurant_id] = dish.prep_minutes

        # Single atomic transaction: merge upserts cleanly on both PostgreSQL & SQLite
        # without ever truncating or breaking active cart/order foreign keys.
        with self._session_factory() as db:
            for r in restaurants:
                db.merge(
                    RestaurantModel(
                        id=r.id,
                        name=r.name,
                        city=r.city,
                        cuisine=r.cuisine,
                        description=r.description,
                        lat=r.lat,
                        lng=r.lng,
                        rating=r.rating,
                        open_hours=r.open_hours,
                        is_open=r.is_open,
                        price_band=r.price_band,
                        min_prep_minutes=min_prep_by_rest.get(r.id, r.min_prep_minutes),
                    )
                )
            db.flush()
            for d in dishes:
                db.merge(
                    DishModel(
                        id=d.id,
                        restaurant_id=d.restaurant_id,
                        name=d.name,
                        veg_type=d.veg_type,
                        jain_friendly=d.jain_friendly,
                        spice_level=d.spice_level,
                        allergens=[a.strip().lower() for a in d.allergens],
                        price=d.price,
                        prep_minutes=d.prep_minutes,
                        rating=d.rating,
                    )
                )
            db.commit()

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return SeedResult(
            restaurants_upserted=len(restaurants),
            dishes_upserted=len(dishes),
            duration_ms=duration_ms,
        )
