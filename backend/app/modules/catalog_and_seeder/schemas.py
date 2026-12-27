from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.auth_and_profile.constants import SupportedCity

VegType = Literal["veg", "egg", "nonveg"]


class RestaurantRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float = Field(ge=0.0, le=5.0)
    open_hours: str
    is_open: bool
    price_band: int = Field(ge=1, le=4)
    min_prep_minutes: int = Field(default=15, ge=0)


class DishRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    restaurant_id: str
    name: str
    veg_type: VegType
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str] = Field(default_factory=list)
    price: int = Field(gt=0)
    prep_minutes: int = Field(ge=0)
    rating: float = Field(ge=0.0, le=5.0)


class DishWithEta(DishRecord):
    eta_mins: int


class RestaurantSearchResult(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    distance_km: float
    eta_mins: int
    exact_match: bool = True
    matching_dishes: list[DishWithEta] = Field(default_factory=list)


class SearchRestaurantsQuery(BaseModel):
    city: SupportedCity
    user_lat: float = Field(ge=-90.0, le=90.0)
    user_lng: float = Field(ge=-180.0, le=180.0)
    query: str | None = None
    cuisine: str | None = None
    max_price: int | None = Field(default=None, gt=0)
    min_rating: float | None = Field(default=None, ge=0.0, le=5.0)
    max_eta_mins: int | None = Field(default=None, gt=0)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    allowed_veg_types: list[VegType] | None = None
    require_jain: bool = False
    excluded_allergens: list[str] = Field(default_factory=list)
    include_closed: bool = False
    limit: int = Field(default=10, ge=1, le=25)


class SearchRestaurantsResponse(BaseModel):
    restaurants: list[RestaurantSearchResult]
    total_matches: int
    near_miss_reason: str | None = None


class GetMenuQuery(BaseModel):
    restaurant_id: str
    user_lat: float = Field(ge=-90.0, le=90.0)
    user_lng: float = Field(ge=-180.0, le=180.0)
    query: str | None = None
    max_price: int | None = Field(default=None, gt=0)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    allowed_veg_types: list[VegType] | None = None
    require_jain: bool = False
    excluded_allergens: list[str] = Field(default_factory=list)
    include_ineligible: bool = False


class RestaurantMenuResult(BaseModel):
    restaurant: RestaurantRecord
    distance_km: float
    eta_mins: int
    dishes: list[DishWithEta]


class SeedResult(BaseModel):
    restaurants_upserted: int
    dishes_upserted: int
    duration_ms: float
