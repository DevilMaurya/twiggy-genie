from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.modules.auth_and_profile.constants import CITY_CENTROIDS, SupportedCity, normalize_city
from app.modules.auth_and_profile.router import require_bearer_user
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.catalog_and_seeder.schemas import (
    GetMenuQuery,
    RestaurantMenuResult,
    SearchRestaurantsQuery,
    SearchRestaurantsResponse,
)
from app.modules.catalog_and_seeder.service import ICatalogService
from app.modules.guardrails_and_sanitization.service import IGuardrailService

router = APIRouter(tags=["catalog"])


def get_catalog_service(request: Request) -> ICatalogService:
    return request.app.state.catalog_service


def get_guardrail_service(request: Request) -> IGuardrailService:
    return request.app.state.guardrail_service


@router.get("/api/restaurants", response_model=SearchRestaurantsResponse)
def search_restaurants(
    query: str | None = None,
    cuisine: str | None = None,
    city: str | None = None,
    max_price: int | None = Query(default=None, gt=0),
    min_rating: float | None = Query(default=None, ge=0.0, le=5.0),
    max_eta_mins: int | None = Query(default=None, gt=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    include_closed: bool = False,
    limit: int = Query(default=10, ge=1, le=25),
    user: AuthUserContext = Depends(require_bearer_user),
    catalog: ICatalogService = Depends(get_catalog_service),
    guardrails: IGuardrailService = Depends(get_guardrail_service),
) -> SearchRestaurantsResponse:
    target_city: SupportedCity = normalize_city(city) if city else user.city
    user_lat, user_lng = (
        (user.lat, user.lng) if target_city == user.city else CITY_CENTROIDS[target_city]
    )
    preds = guardrails.build_catalog_filter_predicates(user)

    q = SearchRestaurantsQuery(
        city=target_city,
        user_lat=user_lat,
        user_lng=user_lng,
        query=query,
        cuisine=cuisine,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_mins=max_eta_mins,
        min_spice=min_spice,
        max_spice=max_spice,
        allowed_veg_types=preds.allowed_veg_types,
        require_jain=preds.require_jain,
        excluded_allergens=preds.excluded_allergens,
        include_closed=include_closed,
        limit=limit,
    )
    return catalog.search_restaurants(q)


@router.get("/api/restaurants/{restaurant_id}/menu", response_model=RestaurantMenuResult)
def get_menu(
    restaurant_id: str,
    query: str | None = None,
    max_price: int | None = Query(default=None, gt=0),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    include_ineligible: bool = False,
    user: AuthUserContext = Depends(require_bearer_user),
    catalog: ICatalogService = Depends(get_catalog_service),
    guardrails: IGuardrailService = Depends(get_guardrail_service),
) -> RestaurantMenuResult:
    preds = guardrails.build_catalog_filter_predicates(user)
    q = GetMenuQuery(
        restaurant_id=restaurant_id,
        user_lat=user.lat,
        user_lng=user.lng,
        query=query,
        max_price=max_price,
        min_spice=min_spice,
        max_spice=max_spice,
        allowed_veg_types=preds.allowed_veg_types,
        require_jain=preds.require_jain,
        excluded_allergens=preds.excluded_allergens,
        include_ineligible=include_ineligible,
    )
    return catalog.get_menu(q)
