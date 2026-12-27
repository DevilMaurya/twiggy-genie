"""Module 02: Idempotent dataset seeder, search, fuzzy match & Haversine ETA engine."""

from app.modules.catalog_and_seeder.eta import compute_eta_mins, compute_travel_mins, haversine_km
from app.modules.catalog_and_seeder.schemas import (
    DishRecord,
    GetMenuQuery,
    RestaurantMenuResult,
    RestaurantRecord,
    RestaurantSearchResult,
    SearchRestaurantsQuery,
    VegType,
)
from app.modules.catalog_and_seeder.seeder import CatalogSeeder, ICatalogSeeder
from app.modules.catalog_and_seeder.service import (
    CatalogService,
    ICatalogService,
    InMemoryCatalogService,
)

__all__ = [
    "CatalogSeeder",
    "CatalogService",
    "DishRecord",
    "GetMenuQuery",
    "ICatalogSeeder",
    "ICatalogService",
    "InMemoryCatalogService",
    "RestaurantMenuResult",
    "RestaurantRecord",
    "RestaurantSearchResult",
    "SearchRestaurantsQuery",
    "VegType",
    "compute_eta_mins",
    "compute_travel_mins",
    "haversine_km",
]
