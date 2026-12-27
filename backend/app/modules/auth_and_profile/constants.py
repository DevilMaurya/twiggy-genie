from __future__ import annotations

from typing import Literal

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]
SupportedCity = Literal["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]

SUPPORTED_DIETS: tuple[DietType, ...] = ("veg", "jain", "eggetarian", "nonveg")
SUPPORTED_CITIES: tuple[SupportedCity, ...] = (
    "Bengaluru",
    "Chennai",
    "Delhi",
    "Hyderabad",
    "Mumbai",
    "Pune",
)

# Empirical city centroids computed from restaurants.json (120 rows, 20 per city)
CITY_CENTROIDS: dict[SupportedCity, tuple[float, float]] = {
    "Bengaluru": (12.96801, 77.58710),
    "Chennai": (13.06893, 80.27467),
    "Delhi": (28.62248, 77.21457),
    "Hyderabad": (17.38923, 78.48036),
    "Mumbai": (19.05897, 72.87822),
    "Pune": (18.51159, 73.87447),
}

_CITY_LOOKUP: dict[str, SupportedCity] = {city.lower(): city for city in SUPPORTED_CITIES}

_ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "treenut": "tree_nut",
    "treenuts": "tree_nut",
    "egg": "egg",
    "eggs": "egg",
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "gluten": "gluten",
    "wheat": "gluten",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
}


def normalize_city(raw: str) -> SupportedCity:
    key = raw.strip().lower()
    if key not in _CITY_LOOKUP:
        raise ValueError(
            f"Unsupported city '{raw}'. Supported cities: {', '.join(SUPPORTED_CITIES)}"
        )
    return _CITY_LOOKUP[key]


def normalize_diet(raw: str) -> DietType:
    key = raw.strip().lower().replace("-", "").replace("_", "")
    mapping: dict[str, DietType] = {
        "veg": "veg",
        "vegetarian": "veg",
        "jain": "jain",
        "eggetarian": "eggetarian",
        "egg": "eggetarian",
        "nonveg": "nonveg",
    }
    if key not in mapping:
        raise ValueError(
            f"Unsupported diet '{raw}'. Supported diets: {', '.join(SUPPORTED_DIETS)}"
        )
    return mapping[key]


def normalize_allergens(raw_list: list[str] | None) -> list[str]:
    if not raw_list:
        return []
    seen: set[str] = set()
    normalized: list[str] = []
    for item in raw_list:
        cleaned = " ".join(item.strip().lower().replace("-", " ").split())
        if not cleaned:
            continue
        canonical = _ALLERGEN_ALIASES.get(cleaned, cleaned.replace(" ", "_"))
        if canonical not in seen:
            seen.add(canonical)
            normalized.append(canonical)
    return normalized
