from __future__ import annotations

from pydantic import BaseModel

from app.modules.cart_and_order_core.schemas import OrderStatus


class OrderStreamEvent(BaseModel):
    event_id: int
    order_id: str
    status: OrderStatus
    message: str
    eta_remaining_mins: int
    created_at: str
