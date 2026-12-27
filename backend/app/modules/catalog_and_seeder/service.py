from __future__ import annotations

import json
from difflib import SequenceMatcher
from pathlib import Path
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import AppError
from app.modules.catalog_and_seeder.eta import compute_eta_mins, compute_travel_mins, haversine_km
from app.modules.catalog_and_seeder.models import DishModel, RestaurantModel
from app.modules.catalog_and_seeder.schemas import (
    DishRecord,
    DishWithEta,
    GetMenuQuery,
    RestaurantMenuResult,
    RestaurantRecord,
    RestaurantSearchResult,
    SearchRestaurantsQuery,
    SearchRestaurantsResponse,
)


def _norm(text: str) -> str:
    return " ".join(text.strip().lower().split())


def _fuzzy_score(query: str, target: str) -> float:
    q = _norm(query)
    t = _norm(target)
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    ratio = SequenceMatcher(None, q, t).ratio()
    q_tokens = set(q.split())
    t_tokens = set(t.split())
    overlap = len(q_tokens & t_tokens) / max(len(q_tokens), 1)
    return max(ratio, overlap * 0.85)


def _dish_passes_filters(
    dish: DishRecord,
    *,
    travel_mins: int,
    max_price: int | None,
    min_spice: int | None,
    max_spice: int | None,
    max_eta_mins: int | None,
    allowed_veg_types: set[str] | None,
    require_jain: bool,
    excluded_allergens: set[str],
    dish_query: str | None = None,
) -> bool:
    if allowed_veg_types is not None and dish.veg_type not in allowed_veg_types:
        return False
    if require_jain and not dish.jain_friendly:
        return False
    if excluded_allergens:
        dish_allergens = {a.strip().lower() for a in dish.allergens}
        if dish_allergens & excluded_allergens:
            return False
        if "egg" in excluded_allergens and dish.veg_type == "egg":
            return False
    if max_price is not None and dish.price > max_price:
        return False
    if min_spice is not None and dish.spice_level < min_spice:
        return False
    if max_spice is not None and dish.spice_level > max_spice:
        return False
    if max_eta_mins is not None and compute_eta_mins(dish.prep_minutes, travel_mins) > max_eta_mins:
        return False
    if dish_query and _norm(dish_query) not in _norm(dish.name):
        return False
    return True


def _run_search(
    restaurants: list[RestaurantRecord],
    dishes_by_rest: dict[str, list[DishRecord]],
    q: SearchRestaurantsQuery,
) -> SearchRestaurantsResponse:
    allowed_veg = set(q.allowed_veg_types) if q.allowed_veg_types is not None else None
    excluded = {a.strip().lower() for a in q.excluded_allergens}
    cuisine_norm = _norm(q.cuisine) if q.cuisine else None
    query_norm = _norm(q.query) if q.query else None

    exact_results: list[tuple[float, RestaurantSearchResult]] = []
    fuzzy_results: list[tuple[float, RestaurantSearchResult]] = []
    filtered_by_eta = 0
    filtered_by_price = 0
    filtered_by_rating = 0

    for rest in restaurants:
        if _norm(rest.city) != _norm(q.city):
            continue
        if not q.include_closed and not rest.is_open:
            continue
        if cuisine_norm and cuisine_norm not in _norm(rest.cuisine):
            continue
        if q.min_rating is not None and rest.rating < q.min_rating:
            filtered_by_rating += 1
            continue

        dist_km = round(haversine_km(q.user_lat, q.user_lng, rest.lat, rest.lng), 2)
        travel_mins = compute_travel_mins(q.user_lat, q.user_lng, rest.lat, rest.lng)
        child_dishes = dishes_by_rest.get(rest.id, [])

        # Safety/constraint-filtered dishes (without requiring query text on dish yet)
        compliant_dishes = [
            d
            for d in child_dishes
            if _dish_passes_filters(
                d,
                travel_mins=travel_mins,
                max_price=q.max_price,
                min_spice=q.min_spice,
                max_spice=q.max_spice,
                max_eta_mins=q.max_eta_mins,
                allowed_veg_types=allowed_veg,
                require_jain=q.require_jain,
                excluded_allergens=excluded,
            )
        ]

        if not compliant_dishes:
            if q.max_eta_mins is not None:
                # Check if relaxing only ETA would match
                without_eta = [
                    d
                    for d in child_dishes
                    if _dish_passes_filters(
                        d,
                        travel_mins=travel_mins,
                        max_price=q.max_price,
                        min_spice=q.min_spice,
                        max_spice=q.max_spice,
                        max_eta_mins=None,
                        allowed_veg_types=allowed_veg,
                        require_jain=q.require_jain,
                        excluded_allergens=excluded,
                    )
                ]
                if without_eta:
                    filtered_by_eta += 1
            if q.max_price is not None:
                without_price = [
                    d
                    for d in child_dishes
                    if _dish_passes_filters(
                        d,
                        travel_mins=travel_mins,
                        max_price=None,
                        min_spice=q.min_spice,
                        max_spice=q.max_spice,
                        max_eta_mins=q.max_eta_mins,
                        allowed_veg_types=allowed_veg,
                        require_jain=q.require_jain,
                        excluded_allergens=excluded,
                    )
                ]
                if without_price:
                    filtered_by_price += 1
            continue

        # Query matching (Pass 1: exact substring; Pass 2: fuzzy restaurant name/cuisine)
        matched_dishes = compliant_dishes
        is_exact = True
        score = rest.rating

        if query_norm:
            rest_exact = query_norm in _norm(rest.name) or query_norm in _norm(rest.cuisine)
            dish_exact = [d for d in compliant_dishes if query_norm in _norm(d.name)]
            if rest_exact:
                matched_dishes = dish_exact if dish_exact else compliant_dishes
                score = 10.0 + rest.rating
            elif dish_exact:
                matched_dishes = dish_exact
                score = 8.0 + rest.rating
            else:
                name_sim = _fuzzy_score(query_norm, rest.name)
                best_dish_sim = max(
                    (_fuzzy_score(query_norm, d.name) for d in compliant_dishes),
                    default=0.0,
                )
                sim = max(name_sim, best_dish_sim)
                if sim > 0.45:
                    is_exact = False
                    score = sim * 5.0 + rest.rating * 0.5
                    matched_dishes = sorted(
                        compliant_dishes,
                        key=lambda d: (_fuzzy_score(query_norm, d.name), d.rating),
                        reverse=True,
                    )
                else:
                    continue

        top_dishes = sorted(
            matched_dishes,
            key=lambda d: (d.rating, -d.price, d.id),
            reverse=True,
        )[:5]
        eta_mins = min(compute_eta_mins(d.prep_minutes, travel_mins) for d in top_dishes)

        result = RestaurantSearchResult(
            id=rest.id,
            name=rest.name,
            city=rest.city,
            cuisine=rest.cuisine,
            description=rest.description,
            lat=rest.lat,
            lng=rest.lng,
            rating=rest.rating,
            open_hours=rest.open_hours,
            is_open=rest.is_open,
            price_band=rest.price_band,
            distance_km=dist_km,
            eta_mins=eta_mins,
            exact_match=is_exact,
            matching_dishes=[
                DishWithEta(
                    **d.model_dump(),
                    eta_mins=compute_eta_mins(d.prep_minutes, travel_mins),
                )
                for d in top_dishes
            ],
        )
        if is_exact:
            exact_results.append((score, result))
        else:
            fuzzy_results.append((score, result))

    chosen = exact_results if exact_results else fuzzy_results
    chosen.sort(key=lambda pair: (pair[0], -pair[1].eta_mins, pair[1].id), reverse=True)
    items = [r for _, r in chosen[: q.limit]]

    near_miss_reason: str | None = None
    if not items:
        reasons: list[str] = []
        if filtered_by_eta:
            reasons.append(f"{filtered_by_eta} restaurants exceeded max_eta_mins={q.max_eta_mins}")
        if filtered_by_price:
            reasons.append(f"{filtered_by_price} restaurants exceeded max_price={q.max_price}")
        if filtered_by_rating:
            reasons.append(f"{filtered_by_rating} restaurants below min_rating={q.min_rating}")
        near_miss_reason = "; ".join(reasons) if reasons else "No restaurants matched your filters."

    return SearchRestaurantsResponse(
        restaurants=items,
        total_matches=len(chosen),
        near_miss_reason=near_miss_reason,
    )


class ICatalogService(Protocol):
    def search_restaurants(self, q: SearchRestaurantsQuery) -> SearchRestaurantsResponse: ...
    def get_menu(self, q: GetMenuQuery) -> RestaurantMenuResult: ...
    def get_restaurant_by_id(self, restaurant_id: str) -> RestaurantRecord | None: ...
    def get_dish_with_restaurant(
        self, dish_id: str
    ) -> tuple[DishRecord, RestaurantRecord] | None: ...
    def get_dishes_by_ids(self, dish_ids: list[str]) -> dict[str, DishRecord]: ...


class CatalogService:
    """SQLAlchemy-backed catalog service (2-query batched search, zero N+1)."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def search_restaurants(self, q: SearchRestaurantsQuery) -> SearchRestaurantsResponse:
        with self._session_factory() as db:
            stmt = select(RestaurantModel).where(RestaurantModel.city == q.city)
            if not q.include_closed:
                stmt = stmt.where(RestaurantModel.is_open.is_(True))
            rest_rows = db.execute(stmt).scalars().all()
            restaurants = [RestaurantRecord.model_validate(r) for r in rest_rows]
            rest_ids = [r.id for r in restaurants]

            dishes_by_rest: dict[str, list[DishRecord]] = {}
            if rest_ids:
                dish_rows = (
                    db.execute(select(DishModel).where(DishModel.restaurant_id.in_(rest_ids)))
                    .scalars()
                    .all()
                )
                for d in dish_rows:
                    dishes_by_rest.setdefault(d.restaurant_id, []).append(
                        DishRecord.model_validate(d)
                    )

        return _run_search(restaurants, dishes_by_rest, q)

    def get_menu(self, q: GetMenuQuery) -> RestaurantMenuResult:
        with self._session_factory() as db:
            rest_row = db.get(RestaurantModel, q.restaurant_id)
            if rest_row is None:
                raise AppError(
                    code="RESTAURANT_NOT_FOUND",
                    message=f"Restaurant '{q.restaurant_id}' not found.",
                    status_code=404,
                )
            rest = RestaurantRecord.model_validate(rest_row)
            dish_rows = (
                db.execute(
                    select(DishModel)
                    .where(DishModel.restaurant_id == q.restaurant_id)
                    .order_by(DishModel.id.asc())
                )
                .scalars()
                .all()
            )
            dishes = [DishRecord.model_validate(d) for d in dish_rows]

        dist_km = round(haversine_km(q.user_lat, q.user_lng, rest.lat, rest.lng), 2)
        travel_mins = compute_travel_mins(q.user_lat, q.user_lng, rest.lat, rest.lng)
        allowed_veg = set(q.allowed_veg_types) if (not q.include_ineligible and q.allowed_veg_types is not None) else None
        excluded = set() if q.include_ineligible else {a.strip().lower() for a in q.excluded_allergens}
        req_jain = False if q.include_ineligible else q.require_jain

        filtered = [
            DishWithEta(
                **d.model_dump(),
                eta_mins=compute_eta_mins(d.prep_minutes, travel_mins),
            )
            for d in dishes
            if _dish_passes_filters(
                d,
                travel_mins=travel_mins,
                max_price=q.max_price,
                min_spice=q.min_spice,
                max_spice=q.max_spice,
                max_eta_mins=None,
                allowed_veg_types=allowed_veg,
                require_jain=req_jain,
                excluded_allergens=excluded,
                dish_query=q.query,
            )
        ]
        eta_mins = (
            min(d.eta_mins for d in filtered)
            if filtered
            else compute_eta_mins(rest.min_prep_minutes, travel_mins)
        )
        return RestaurantMenuResult(
            restaurant=rest,
            distance_km=dist_km,
            eta_mins=eta_mins,
            dishes=filtered,
        )

    def get_restaurant_by_id(self, restaurant_id: str) -> RestaurantRecord | None:
        with self._session_factory() as db:
            row = db.get(RestaurantModel, restaurant_id)
            return RestaurantRecord.model_validate(row) if row is not None else None

    def get_dish_with_restaurant(
        self, dish_id: str
    ) -> tuple[DishRecord, RestaurantRecord] | None:
        with self._session_factory() as db:
            row = db.execute(
                select(DishModel, RestaurantModel)
                .join(RestaurantModel, DishModel.restaurant_id == RestaurantModel.id)
                .where(DishModel.id == dish_id)
            ).first()
            if row is None:
                return None
            dish_row, rest_row = row
            return DishRecord.model_validate(dish_row), RestaurantRecord.model_validate(rest_row)

    def get_dishes_by_ids(self, dish_ids: list[str]) -> dict[str, DishRecord]:
        if not dish_ids:
            return {}
        with self._session_factory() as db:
            rows = (
                db.execute(select(DishModel).where(DishModel.id.in_(list(set(dish_ids)))))
                .scalars()
                .all()
            )
            return {d.id: DishRecord.model_validate(d) for d in rows}


class InMemoryCatalogService:
    """Full-fidelity in-memory mock implementing ICatalogService from dataset JSON arrays."""

    def __init__(
        self,
        restaurants: list[RestaurantRecord],
        dishes: list[DishRecord],
    ) -> None:
        self._restaurants: dict[str, RestaurantRecord] = {}
        self._dishes: dict[str, DishRecord] = {d.id: d for d in dishes}
        self._dishes_by_rest: dict[str, list[DishRecord]] = {}

        min_prep: dict[str, int] = {}
        for d in dishes:
            self._dishes_by_rest.setdefault(d.restaurant_id, []).append(d)
            prev = min_prep.get(d.restaurant_id)
            if prev is None or d.prep_minutes < prev:
                min_prep[d.restaurant_id] = d.prep_minutes

        for r in restaurants:
            self._restaurants[r.id] = r.model_copy(
                update={"min_prep_minutes": min_prep.get(r.id, r.min_prep_minutes)}
            )

    @classmethod
    def from_files(cls, restaurants_path: str | Path, dishes_path: str | Path) -> InMemoryCatalogService:
        raw_r = json.loads(Path(restaurants_path).read_text(encoding="utf-8"))
        raw_d = json.loads(Path(dishes_path).read_text(encoding="utf-8"))
        return cls(
            restaurants=[RestaurantRecord.model_validate(x) for x in raw_r],
            dishes=[DishRecord.model_validate(x) for x in raw_d],
        )

    def search_restaurants(self, q: SearchRestaurantsQuery) -> SearchRestaurantsResponse:
        return _run_search(list(self._restaurants.values()), self._dishes_by_rest, q)

    def get_menu(self, q: GetMenuQuery) -> RestaurantMenuResult:
        rest = self._restaurants.get(q.restaurant_id)
        if rest is None:
            raise AppError(
                code="RESTAURANT_NOT_FOUND",
                message=f"Restaurant '{q.restaurant_id}' not found.",
                status_code=404,
            )
        dishes = sorted(self._dishes_by_rest.get(rest.id, []), key=lambda d: d.id)
        dist_km = round(haversine_km(q.user_lat, q.user_lng, rest.lat, rest.lng), 2)
        travel_mins = compute_travel_mins(q.user_lat, q.user_lng, rest.lat, rest.lng)
        allowed_veg = set(q.allowed_veg_types) if (not q.include_ineligible and q.allowed_veg_types is not None) else None
        excluded = set() if q.include_ineligible else {a.strip().lower() for a in q.excluded_allergens}
        req_jain = False if q.include_ineligible else q.require_jain

        filtered = [
            DishWithEta(**d.model_dump(), eta_mins=compute_eta_mins(d.prep_minutes, travel_mins))
            for d in dishes
            if _dish_passes_filters(
                d,
                travel_mins=travel_mins,
                max_price=q.max_price,
                min_spice=q.min_spice,
                max_spice=q.max_spice,
                max_eta_mins=None,
                allowed_veg_types=allowed_veg,
                require_jain=req_jain,
                excluded_allergens=excluded,
                dish_query=q.query,
            )
        ]
        eta_mins = (
            min(d.eta_mins for d in filtered)
            if filtered
            else compute_eta_mins(rest.min_prep_minutes, travel_mins)
        )
        return RestaurantMenuResult(
            restaurant=rest,
            distance_km=dist_km,
            eta_mins=eta_mins,
            dishes=filtered,
        )

    def get_restaurant_by_id(self, restaurant_id: str) -> RestaurantRecord | None:
        return self._restaurants.get(restaurant_id)

    def get_dish_with_restaurant(
        self, dish_id: str
    ) -> tuple[DishRecord, RestaurantRecord] | None:
        dish = self._dishes.get(dish_id)
        if dish is None:
            return None
        rest = self._restaurants.get(dish.restaurant_id)
        if rest is None:
            return None
        return dish, rest

    def get_dishes_by_ids(self, dish_ids: list[str]) -> dict[str, DishRecord]:
        return {did: self._dishes[did] for did in dish_ids if did in self._dishes}
