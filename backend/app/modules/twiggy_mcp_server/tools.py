from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.core.errors import AppError
from app.modules.auth_and_profile.constants import CITY_CENTROIDS, SupportedCity, normalize_city
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.auth_and_profile.service import IAuthProfileService
from app.modules.cart_and_order_core.schemas import (
    CartMutationMode,
    MutateCartInput,
    PlaceOrderInput,
)
from app.modules.cart_and_order_core.service import ICartOrderService
from app.modules.catalog_and_seeder.schemas import GetMenuQuery, SearchRestaurantsQuery
from app.modules.catalog_and_seeder.service import ICatalogService
from app.modules.guardrails_and_sanitization.service import IGuardrailService


@dataclass(frozen=True, slots=True)
class McpServerDeps:
    auth_service: IAuthProfileService
    catalog_service: ICatalogService
    guardrail_service: IGuardrailService
    cart_order_service: ICartOrderService


# --- Typed Zod/Pydantic Input Schemas (exact 8 required tools, zero user_id arg) ---


class SearchRestaurantsArgs(BaseModel):
    query: str | None = None
    cuisine: str | None = None
    city: str | None = None
    max_price: int | None = Field(default=None, gt=0)
    min_rating: float | None = Field(default=None, ge=0.0, le=5.0)
    max_eta_mins: int | None = Field(default=None, gt=0)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    limit: int = Field(default=10, ge=1, le=25)


class GetMenuArgs(BaseModel):
    restaurant_id: str
    query: str | None = None
    max_price: int | None = Field(default=None, gt=0)
    min_spice: int | None = Field(default=None, ge=0, le=5)
    max_spice: int | None = Field(default=None, ge=0, le=5)
    include_ineligible: bool = False


class AddToCartArgs(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=50)
    mode: CartMutationMode = "add"
    replace_cart: bool = False


class ViewCartArgs(BaseModel):
    pass


class PreviewOrderArgs(BaseModel):
    pass


class PlaceOrderArgs(BaseModel):
    confirmation_id: str
    high_value_confirmed: bool = False


class TrackOrderArgs(BaseModel):
    order_id: str | None = None


class CancelOrderArgs(BaseModel):
    order_id: str


_SUGGESTED_ACTIONS: dict[str, str] = {
    "RESTAURANT_CLOSED": "Call search_restaurants to find an open restaurant nearby.",
    "ALLERGEN_VIOLATION": "Call search_restaurants or get_menu to pick a safe allergen-free alternative.",
    "DIET_VIOLATION": "Call search_restaurants or get_menu to pick a dish that matches the user's diet.",
    "DIFFERENT_RESTAURANT": "Ask the user if they want to replace their current cart, then retry with replace_cart=true.",
    "CONFIRMATION_INVALID_OR_EXPIRED": "Call preview_order to obtain a fresh confirmation_id and confirm with the user before calling place_order.",
    "HIGH_VALUE_CONFIRMATION_REQUIRED": "Show the >₹2,000 total to the user and ask for explicit secondary confirmation before passing high_value_confirmed=true.",
    "CANNOT_CANCEL_ORDER": "Inform the user that the order is already being prepared or delivered and cannot be cancelled.",
    "CART_EMPTY": "Call search_restaurants/get_menu and add_to_cart before preview_order.",
    "RESTAURANT_NOT_FOUND": "Call search_restaurants to find a valid restaurant_id (e.g., R001).",
    "DISH_NOT_FOUND": "Call get_menu to find a valid dish_id (e.g., D0001).",
    "ORDER_NOT_FOUND": "Call track_order without an order_id to check the user's latest order.",
}


def _ok_result(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
        "structuredContent": data,
        "isError": False,
    }


def _err_result(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "error_code": code,
        "message": message,
        "details": details or {},
        "suggested_action": _SUGGESTED_ACTIONS.get(
            code, "Review the input arguments and try again."
        ),
    }
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": True,
    }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "search_restaurants",
        "description": (
            "Search open restaurants and matching safe dishes in the user's city. "
            "Automatically enforces the user's diet and allergen exclusions and computes delivery ETA."
        ),
        "inputSchema": SearchRestaurantsArgs.model_json_schema(),
    },
    {
        "name": "get_menu",
        "description": (
            "Get a restaurant's menu (e.g., restaurant_id='R001') with ETA, diet/allergen "
            "orderability flags, and sanitized merchant note."
        ),
        "inputSchema": GetMenuArgs.model_json_schema(),
    },
    {
        "name": "add_to_cart",
        "description": (
            "Add, set quantity, or remove a dish (e.g., dish_id='D0001') in the authenticated user's "
            "single-restaurant cart. Blocks closed restaurants, allergens, and diet violations in code."
        ),
        "inputSchema": AddToCartArgs.model_json_schema(),
    },
    {
        "name": "view_cart",
        "description": "View the authenticated user's current cart, subtotal, total, ETA, and budget flags.",
        "inputSchema": ViewCartArgs.model_json_schema(),
    },
    {
        "name": "preview_order",
        "description": (
            "Preview the current cart using the user's profile delivery address and mint a "
            "short-lived confirmation_id required by place_order."
        ),
        "inputSchema": PreviewOrderArgs.model_json_schema(),
    },
    {
        "name": "place_order",
        "description": (
            "Place an order atomically. NEVER succeeds without a valid, unexpired confirmation_id "
            "from preview_order (and high_value_confirmed=true when total exceeds ₹2,000)."
        ),
        "inputSchema": PlaceOrderArgs.model_json_schema(),
    },
    {
        "name": "track_order",
        "description": "Track an order (defaults to the user's latest order) and its lifecycle timeline.",
        "inputSchema": TrackOrderArgs.model_json_schema(),
    },
    {
        "name": "cancel_order",
        "description": "Cancel an order owned by the user while its status is PLACED or ACCEPTED.",
        "inputSchema": CancelOrderArgs.model_json_schema(),
    },
]

_TOOL_ARG_MODELS: dict[str, type[BaseModel]] = {
    "search_restaurants": SearchRestaurantsArgs,
    "get_menu": GetMenuArgs,
    "add_to_cart": AddToCartArgs,
    "view_cart": ViewCartArgs,
    "preview_order": PreviewOrderArgs,
    "place_order": PlaceOrderArgs,
    "track_order": TrackOrderArgs,
    "cancel_order": CancelOrderArgs,
}


class McpToolExecutor:
    """Stateless per-request executor bound to a verified AuthUserContext."""

    def __init__(self, deps: McpServerDeps) -> None:
        self._deps = deps

    def list_tools(self) -> list[dict[str, Any]]:
        return list(TOOL_DEFINITIONS)

    def call_tool(
        self,
        user: AuthUserContext,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        model_cls = _TOOL_ARG_MODELS.get(name)
        if model_cls is None:
            return _err_result("UNKNOWN_TOOL", f"Tool '{name}' is not registered.")

        try:
            args = model_cls.model_validate(arguments or {})
        except ValidationError as exc:
            return _err_result(
                "VALIDATION_ERROR",
                f"Invalid arguments for tool '{name}'.",
                {"errors": json.loads(exc.json())},
            )

        try:
            if name == "search_restaurants":
                assert isinstance(args, SearchRestaurantsArgs)
                return _ok_result(self._search_restaurants(user, args))
            if name == "get_menu":
                assert isinstance(args, GetMenuArgs)
                return _ok_result(self._get_menu(user, args))
            if name == "add_to_cart":
                assert isinstance(args, AddToCartArgs)
                cart = self._deps.cart_order_service.mutate_cart(
                    user,
                    MutateCartInput(
                        dish_id=args.dish_id,
                        quantity=args.quantity,
                        mode=args.mode,
                        replace_cart=args.replace_cart,
                    ),
                )
                return _ok_result(cart.model_dump())
            if name == "view_cart":
                return _ok_result(self._deps.cart_order_service.get_cart(user).model_dump())
            if name == "preview_order":
                return _ok_result(self._deps.cart_order_service.preview_order(user).model_dump())
            if name == "place_order":
                assert isinstance(args, PlaceOrderArgs)
                res = self._deps.cart_order_service.place_order(
                    user,
                    PlaceOrderInput(
                        confirmation_id=args.confirmation_id,
                        high_value_confirmed=args.high_value_confirmed,
                    ),
                )
                return _ok_result(res.model_dump())
            if name == "track_order":
                assert isinstance(args, TrackOrderArgs)
                res = self._deps.cart_order_service.track_order(user, order_id=args.order_id)
                return _ok_result(res.model_dump())
            if name == "cancel_order":
                assert isinstance(args, CancelOrderArgs)
                res = self._deps.cart_order_service.cancel_order(user, order_id=args.order_id)
                return _ok_result(res.model_dump())
        except AppError as exc:
            return _err_result(exc.code, exc.message, exc.details)
        except ValueError as exc:
            return _err_result("VALIDATION_ERROR", str(exc))

        return _err_result("UNKNOWN_TOOL", f"Unhandled tool '{name}'.")

    def _search_restaurants(
        self, user: AuthUserContext, args: SearchRestaurantsArgs
    ) -> dict[str, Any]:
        target_city: SupportedCity = normalize_city(args.city) if args.city else user.city
        lat, lng = (
            (user.lat, user.lng) if target_city == user.city else CITY_CENTROIDS[target_city]
        )
        preds = self._deps.guardrail_service.build_catalog_filter_predicates(user)
        resp = self._deps.catalog_service.search_restaurants(
            SearchRestaurantsQuery(
                city=target_city,
                user_lat=lat,
                user_lng=lng,
                query=args.query,
                cuisine=args.cuisine,
                max_price=args.max_price,
                min_rating=args.min_rating,
                max_eta_mins=args.max_eta_mins,
                min_spice=args.min_spice,
                max_spice=args.max_spice,
                allowed_veg_types=preds.allowed_veg_types,
                require_jain=preds.require_jain,
                excluded_allergens=preds.excluded_allergens,
                include_closed=False,
                limit=args.limit,
            )
        )
        restaurants_out: list[dict[str, Any]] = []
        for r in resp.restaurants:
            san = self._deps.guardrail_service.sanitize_merchant_text(r.description)
            restaurants_out.append(
                {
                    "id": r.id,
                    "name": r.name,
                    "city": r.city,
                    "cuisine": r.cuisine,
                    "rating": r.rating,
                    "eta_mins": r.eta_mins,
                    "is_open": r.is_open,
                    "open_hours": r.open_hours,
                    "exact_match": r.exact_match,
                    "untrusted_merchant_note": san.safe_text,
                    "matching_dishes": [d.model_dump() for d in r.matching_dishes],
                }
            )
        return {
            "restaurants": restaurants_out,
            "total_matches": resp.total_matches,
            "near_miss_reason": resp.near_miss_reason,
        }

    def _get_menu(self, user: AuthUserContext, args: GetMenuArgs) -> dict[str, Any]:
        preds = self._deps.guardrail_service.build_catalog_filter_predicates(user)
        resp = self._deps.catalog_service.get_menu(
            GetMenuQuery(
                restaurant_id=args.restaurant_id,
                user_lat=user.lat,
                user_lng=user.lng,
                query=args.query,
                max_price=args.max_price,
                min_spice=args.min_spice,
                max_spice=args.max_spice,
                allowed_veg_types=preds.allowed_veg_types,
                require_jain=preds.require_jain,
                excluded_allergens=preds.excluded_allergens,
                include_ineligible=args.include_ineligible,
            )
        )
        san = self._deps.guardrail_service.sanitize_merchant_text(resp.restaurant.description)
        dishes_out: list[dict[str, Any]] = []
        for d in resp.dishes:
            elig = self._deps.guardrail_service.evaluate_dish_eligibility(
                user, d, resp.restaurant
            )
            dishes_out.append(
                {
                    "id": d.id,
                    "name": d.name,
                    "veg_type": d.veg_type,
                    "jain_friendly": d.jain_friendly,
                    "spice_level": d.spice_level,
                    "allergens": d.allergens,
                    "price": d.price,
                    "prep_minutes": d.prep_minutes,
                    "eta_mins": d.eta_mins,
                    "rating": d.rating,
                    "is_orderable": elig.allowed,
                    "blocked_reason": (
                        elig.violations[0].message if not elig.allowed else None
                    ),
                }
            )
        return {
            "restaurant": {
                "id": resp.restaurant.id,
                "name": resp.restaurant.name,
                "city": resp.restaurant.city,
                "cuisine": resp.restaurant.cuisine,
                "rating": resp.restaurant.rating,
                "is_open": resp.restaurant.is_open,
                "open_hours": resp.restaurant.open_hours,
                "eta_mins": resp.eta_mins,
                "untrusted_merchant_note": san.safe_text,
            },
            "dishes": dishes_out,
        }
