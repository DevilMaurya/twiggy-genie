from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.modules.auth_and_profile.router import require_bearer_user
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.cart_and_order_core.schemas import (
    CancelOrderResult,
    CartView,
    MutateCartInput,
    OrderStatusView,
)
from app.modules.cart_and_order_core.service import ICartOrderService

router = APIRouter(tags=["cart_and_orders"])


def get_cart_order_service(request: Request) -> ICartOrderService:
    return request.app.state.cart_order_service


@router.get("/api/cart", response_model=CartView)
def get_cart(
    user: AuthUserContext = Depends(require_bearer_user),
    service: ICartOrderService = Depends(get_cart_order_service),
) -> CartView:
    return service.get_cart(user)


@router.post("/api/cart/items", response_model=CartView)
def mutate_cart_items(
    payload: MutateCartInput,
    user: AuthUserContext = Depends(require_bearer_user),
    service: ICartOrderService = Depends(get_cart_order_service),
) -> CartView:
    return service.mutate_cart(user, payload)


@router.get("/api/orders", response_model=list[OrderStatusView])
def list_orders(
    limit: int = Query(default=20, ge=1, le=50),
    user: AuthUserContext = Depends(require_bearer_user),
    service: ICartOrderService = Depends(get_cart_order_service),
) -> list[OrderStatusView]:
    return service.list_orders(user, limit=limit)


@router.get("/api/orders/{order_id}", response_model=OrderStatusView)
def get_order(
    order_id: str,
    user: AuthUserContext = Depends(require_bearer_user),
    service: ICartOrderService = Depends(get_cart_order_service),
) -> OrderStatusView:
    return service.track_order(user, order_id=order_id)


@router.post("/api/orders/{order_id}/cancel", response_model=CancelOrderResult)
def cancel_order(
    order_id: str,
    user: AuthUserContext = Depends(require_bearer_user),
    service: ICartOrderService = Depends(get_cart_order_service),
) -> CancelOrderResult:
    return service.cancel_order(user, order_id=order_id)
