from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

CartMutationMode = Literal["add", "set", "remove"]
OrderStatus = Literal[
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
]


class MutateCartInput(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=50)
    mode: CartMutationMode = "add"
    replace_cart: bool = False


class CartRestaurantSummary(BaseModel):
    id: str
    name: str
    cuisine: str
    is_open: bool
    open_hours: str


class CartItemView(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] = Field(default_factory=list)


class CartView(BaseModel):
    restaurant: CartRestaurantSummary | None = None
    items: list[CartItemView] = Field(default_factory=list)
    subtotal: int = 0
    delivery_fee: int = 0
    total_amount: int = 0
    eta_mins: int = 0
    user_budget: int = 500
    over_budget: bool = False
    requires_high_value_confirm: bool = False


class OrderPreview(BaseModel):
    confirmation_id: str
    expires_at: str
    restaurant: CartRestaurantSummary
    items: list[CartItemView]
    subtotal: int
    delivery_fee: int
    total_amount: int
    eta_mins: int
    delivery_address: str
    requires_high_value_confirm: bool
    over_budget: bool


class PlaceOrderInput(BaseModel):
    confirmation_id: str
    high_value_confirmed: bool = False


class PlacedOrderResult(BaseModel):
    order_id: str
    status: Literal["PLACED"] = "PLACED"
    eta_mins: int
    total_amount: int


class OrderItemView(BaseModel):
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int


class OrderEventView(BaseModel):
    event_id: int
    status: OrderStatus
    message: str
    created_at: str


class OrderStatusView(BaseModel):
    order_id: str
    restaurant_id: str
    restaurant_name: str
    status: OrderStatus
    subtotal: int
    delivery_fee: int
    total_amount: int
    eta_mins: int
    delivery_address: str
    items: list[OrderItemView]
    timeline: list[OrderEventView]
    created_at: str


class CancelOrderResult(BaseModel):
    order_id: str
    status: Literal["CANCELLED"] = "CANCELLED"


class OrderPreferenceSummary(BaseModel):
    """Compact past-order summary injected into Genie prompt for G2 memory."""

    restaurant_id: str
    restaurant_name: str
    cuisine: str
    order_count: int
    favorite_dishes: list[str]
    avg_total: int
