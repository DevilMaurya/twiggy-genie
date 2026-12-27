from __future__ import annotations

import hashlib
import threading
import uuid
from collections import Counter
from datetime import timedelta
from typing import Protocol

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import IClock, SystemClock, ensure_utc
from app.core.errors import AppError
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.cart_and_order_core.models import (
    CartItemModel,
    CartModel,
    OrderConfirmationModel,
    OrderEventModel,
    OrderItemModel,
    OrderModel,
)
from app.modules.cart_and_order_core.schemas import (
    CancelOrderResult,
    CartItemView,
    CartRestaurantSummary,
    CartView,
    MutateCartInput,
    OrderEventView,
    OrderItemView,
    OrderPreferenceSummary,
    OrderPreview,
    OrderStatusView,
    PlaceOrderInput,
    PlacedOrderResult,
)
from app.modules.catalog_and_seeder.eta import compute_eta_mins, compute_travel_mins
from app.modules.catalog_and_seeder.schemas import DishRecord, RestaurantRecord
from app.modules.catalog_and_seeder.service import ICatalogService
from app.modules.guardrails_and_sanitization.service import IGuardrailService

CONFIRMATION_TTL_MINUTES = 10
DELIVERY_FEE_RUPEES = 0  # Decision D3: transparent zero fee so budget checks match intents.json
CANCELLABLE_STATUSES = ("PLACED", "ACCEPTED")


def compute_cart_hash(
    user_id: str,
    restaurant_id: str,
    items: list[tuple[str, int, int]],
    total_amount: int,
) -> str:
    sorted_part = "|".join(
        f"{dish_id}:{qty}:{price}" for dish_id, qty, price in sorted(items)
    )
    payload = f"{user_id}|{restaurant_id}|{sorted_part}|{total_amount}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class IOrderLifecycleHook(Protocol):
    """Hook implemented by Module 05 (order_simulator_and_events)."""

    def on_order_placed(self, *, order_id: str, user_id: str, eta_mins: int) -> None: ...
    def on_order_cancelled(
        self, *, order_id: str, user_id: str, event: OrderEventView
    ) -> None: ...


class NoOpOrderLifecycleHook:
    def on_order_placed(self, *, order_id: str, user_id: str, eta_mins: int) -> None:
        return None

    def on_order_cancelled(
        self, *, order_id: str, user_id: str, event: OrderEventView
    ) -> None:
        return None


class ICartOrderService(Protocol):
    def get_cart(self, user: AuthUserContext) -> CartView: ...
    def mutate_cart(self, user: AuthUserContext, payload: MutateCartInput) -> CartView: ...
    def preview_order(self, user: AuthUserContext) -> OrderPreview: ...
    def place_order(
        self, user: AuthUserContext, payload: PlaceOrderInput
    ) -> PlacedOrderResult: ...
    def track_order(
        self, user: AuthUserContext, order_id: str | None = None
    ) -> OrderStatusView: ...
    def cancel_order(self, user: AuthUserContext, order_id: str) -> CancelOrderResult: ...
    def list_orders(self, user: AuthUserContext, limit: int = 20) -> list[OrderStatusView]: ...
    def get_recent_order_summaries(
        self, user_id: str, limit: int = 5
    ) -> list[OrderPreferenceSummary]: ...
    def replace_cart_with_items(
        self,
        user: AuthUserContext,
        restaurant_id: str,
        items: list[tuple[str, int]],
    ) -> CartView: ...


def _build_cart_view(
    user: AuthUserContext,
    rest: RestaurantRecord | None,
    items: list[tuple[DishRecord, int, int]],
    guardrails: IGuardrailService,
) -> CartView:
    if rest is None or not items:
        return CartView(user_budget=user.default_budget)

    item_views: list[CartItemView] = []
    subtotal = 0
    max_prep = 0
    for dish, qty, unit_price in sorted(items, key=lambda x: x[0].id):
        line_total = unit_price * qty
        subtotal += line_total
        if dish.prep_minutes > max_prep:
            max_prep = dish.prep_minutes
        item_views.append(
            CartItemView(
                dish_id=dish.id,
                name=dish.name,
                quantity=qty,
                unit_price=unit_price,
                line_total=line_total,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=list(dish.allergens),
            )
        )

    travel_mins = compute_travel_mins(user.lat, user.lng, rest.lat, rest.lng)
    eta_mins = compute_eta_mins(max_prep, travel_mins)
    total = subtotal + DELIVERY_FEE_RUPEES
    threshold = guardrails.evaluate_order_threshold(total, user.default_budget)

    return CartView(
        restaurant=CartRestaurantSummary(
            id=rest.id,
            name=rest.name,
            cuisine=rest.cuisine,
            is_open=rest.is_open,
            open_hours=rest.open_hours,
        ),
        items=item_views,
        subtotal=subtotal,
        delivery_fee=DELIVERY_FEE_RUPEES,
        total_amount=total,
        eta_mins=eta_mins,
        user_budget=user.default_budget,
        over_budget=threshold.exceeds_user_budget,
        requires_high_value_confirm=threshold.requires_high_value_confirm,
    )


class CartOrderService:
    """SQLAlchemy-backed transactional cart & order service (PostgreSQL & SQLite)."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        catalog: ICatalogService,
        guardrails: IGuardrailService,
        *,
        lifecycle_hook: IOrderLifecycleHook | None = None,
        clock: IClock | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._catalog = catalog
        self._guardrails = guardrails
        self._hook = lifecycle_hook or NoOpOrderLifecycleHook()
        self._clock = clock or SystemClock()

    def set_lifecycle_hook(self, hook: IOrderLifecycleHook) -> None:
        self._hook = hook

    def _load_cart_parts(
        self, db: Session, user_id: str
    ) -> tuple[CartModel | None, RestaurantRecord | None, list[tuple[DishRecord, int, int]]]:
        cart = db.execute(select(CartModel).where(CartModel.user_id == user_id)).scalar_one_or_none()
        if cart is None or not cart.restaurant_id:
            return cart, None, []
        rows = db.execute(
            select(CartItemModel).where(CartItemModel.cart_id == cart.id)
        ).scalars().all()
        if not rows:
            return cart, None, []
        rest = self._catalog.get_restaurant_by_id(cart.restaurant_id)
        dishes_map = self._catalog.get_dishes_by_ids([r.dish_id for r in rows])
        parts: list[tuple[DishRecord, int, int]] = []
        for r in rows:
            dish = dishes_map.get(r.dish_id)
            if dish is not None:
                parts.append((dish, r.quantity, r.unit_price))
        return cart, rest, parts

    def get_cart(self, user: AuthUserContext) -> CartView:
        with self._session_factory() as db:
            _cart, rest, parts = self._load_cart_parts(db, user.user_id)
        return _build_cart_view(user, rest, parts, self._guardrails)

    def mutate_cart(self, user: AuthUserContext, payload: MutateCartInput) -> CartView:
        found = self._catalog.get_dish_with_restaurant(payload.dish_id)
        if found is None:
            raise AppError(
                code="DISH_NOT_FOUND",
                message=f"Dish '{payload.dish_id}' not found.",
                status_code=404,
            )
        dish, rest = found

        # Removal does not need to block if dish became ineligible later
        if payload.mode != "remove" and payload.quantity > 0:
            self._guardrails.assert_cart_action_allowed(user, dish, rest)

        now = self._clock.now()
        with self._session_factory() as db:
            cart = db.execute(
                select(CartModel).where(CartModel.user_id == user.user_id)
            ).scalar_one_or_none()
            if cart is None:
                if payload.mode == "remove" or payload.quantity == 0:
                    return CartView(user_budget=user.default_budget)
                cart = CartModel(
                    id=str(uuid.uuid4()),
                    user_id=user.user_id,
                    restaurant_id=rest.id,
                    updated_at=now,
                )
                db.add(cart)
                db.flush()

            existing_items = db.execute(
                select(CartItemModel).where(CartItemModel.cart_id == cart.id)
            ).scalars().all()
            by_dish = {item.dish_id: item for item in existing_items}

            if (
                payload.mode != "remove"
                and payload.quantity > 0
                and cart.restaurant_id
                and existing_items
                and cart.restaurant_id != rest.id
            ):
                if not payload.replace_cart:
                    current_rest = self._catalog.get_restaurant_by_id(cart.restaurant_id)
                    raise AppError(
                        code="DIFFERENT_RESTAURANT",
                        message=(
                            f"Your cart already has items from "
                            f"{current_rest.name if current_rest else cart.restaurant_id}. "
                            "Confirm replace_cart=true to switch restaurants."
                        ),
                        status_code=409,
                        details={
                            "current_restaurant_id": cart.restaurant_id,
                            "current_restaurant_name": current_rest.name if current_rest else None,
                            "requested_restaurant_id": rest.id,
                            "requested_restaurant_name": rest.name,
                        },
                    )
                db.execute(delete(CartItemModel).where(CartItemModel.cart_id == cart.id))
                by_dish.clear()
                cart.restaurant_id = rest.id

            if not cart.restaurant_id and payload.mode != "remove" and payload.quantity > 0:
                cart.restaurant_id = rest.id

            current_item = by_dish.get(dish.id)
            if payload.mode == "remove" or (payload.mode == "set" and payload.quantity == 0):
                if current_item is not None:
                    db.delete(current_item)
                    db.flush()
            elif payload.mode == "set":
                new_qty = payload.quantity
                if new_qty > 50:
                    raise AppError(
                        code="VALIDATION_ERROR",
                        message="Maximum quantity per dish is 50.",
                        status_code=400,
                    )
                if current_item is not None:
                    current_item.quantity = new_qty
                    current_item.unit_price = dish.price
                else:
                    db.add(
                        CartItemModel(
                            id=str(uuid.uuid4()),
                            cart_id=cart.id,
                            dish_id=dish.id,
                            quantity=new_qty,
                            unit_price=dish.price,
                        )
                    )
            else:  # add
                if payload.quantity <= 0:
                    raise AppError(
                        code="VALIDATION_ERROR",
                        message="Quantity must be at least 1 for mode='add'.",
                        status_code=400,
                    )
                new_qty = (current_item.quantity if current_item else 0) + payload.quantity
                if new_qty > 50:
                    raise AppError(
                        code="VALIDATION_ERROR",
                        message="Maximum quantity per dish is 50.",
                        status_code=400,
                    )
                if current_item is not None:
                    current_item.quantity = new_qty
                    current_item.unit_price = dish.price
                else:
                    db.add(
                        CartItemModel(
                            id=str(uuid.uuid4()),
                            cart_id=cart.id,
                            dish_id=dish.id,
                            quantity=new_qty,
                            unit_price=dish.price,
                        )
                    )

            db.flush()
            remaining = db.execute(
                select(CartItemModel).where(CartItemModel.cart_id == cart.id)
            ).scalars().all()
            if not remaining:
                cart.restaurant_id = None
            cart.updated_at = now
            db.commit()

        return self.get_cart(user)

    def replace_cart_with_items(
        self,
        user: AuthUserContext,
        restaurant_id: str,
        items: list[tuple[str, int]],
    ) -> CartView:
        """V2 Hook for Module 11 (group_orders) atomic host checkout handoff."""
        rest = self._catalog.get_restaurant_by_id(restaurant_id)
        if rest is None:
            raise AppError(
                code="RESTAURANT_NOT_FOUND",
                message=f"Restaurant '{restaurant_id}' not found.",
                status_code=404,
            )
        if not rest.is_open:
            raise AppError(
                code="RESTAURANT_CLOSED",
                message=f"{rest.name} is currently closed and cannot take orders.",
                status_code=422,
                details={
                    "restaurant_id": rest.id,
                    "restaurant_name": rest.name,
                    "open_hours": rest.open_hours,
                },
            )
        if not items:
            raise AppError(
                code="CART_EMPTY",
                message="Cannot import an empty group order.",
                status_code=404,
            )

        merged: dict[str, int] = {}
        for dish_id, qty in items:
            if qty <= 0:
                continue
            merged[dish_id] = merged.get(dish_id, 0) + qty

        dishes_map = self._catalog.get_dishes_by_ids(list(merged.keys()))
        for dish_id, qty in merged.items():
            dish = dishes_map.get(dish_id)
            if dish is None or dish.restaurant_id != restaurant_id:
                raise AppError(
                    code="DISH_NOT_FOUND",
                    message=f"Dish '{dish_id}' not found at restaurant '{restaurant_id}'.",
                    status_code=404,
                )
            if qty > 50:
                raise AppError(
                    code="VALIDATION_ERROR",
                    message=f"Merged quantity for '{dish.name}' exceeds max of 50.",
                    status_code=400,
                )

        now = self._clock.now()
        with self._session_factory() as db:
            cart = db.execute(
                select(CartModel).where(CartModel.user_id == user.user_id)
            ).scalar_one_or_none()
            if cart is None:
                cart = CartModel(
                    id=str(uuid.uuid4()),
                    user_id=user.user_id,
                    restaurant_id=restaurant_id,
                    updated_at=now,
                )
                db.add(cart)
                db.flush()
            else:
                db.execute(delete(CartItemModel).where(CartItemModel.cart_id == cart.id))
                cart.restaurant_id = restaurant_id
                cart.updated_at = now

            for dish_id, qty in merged.items():
                db.add(
                    CartItemModel(
                        id=str(uuid.uuid4()),
                        cart_id=cart.id,
                        dish_id=dish_id,
                        quantity=qty,
                        unit_price=dishes_map[dish_id].price,
                    )
                )
            db.commit()

        return self.get_cart(user)

    def preview_order(self, user: AuthUserContext) -> OrderPreview:
        with self._session_factory() as db:
            _cart, rest, parts = self._load_cart_parts(db, user.user_id)
            if rest is None or not parts:
                raise AppError(
                    code="CART_EMPTY",
                    message="Your cart is empty. Add items before previewing an order.",
                    status_code=404,
                )

            # Re-validate every dish against current user profile & restaurant open flag
            for dish, _qty, _price in parts:
                self._guardrails.assert_cart_action_allowed(user, dish, rest)

            view = _build_cart_view(user, rest, parts, self._guardrails)
            cart_hash = compute_cart_hash(
                user.user_id,
                rest.id,
                [(d.id, qty, unit_price) for d, qty, unit_price in parts],
                view.total_amount,
            )
            now = self._clock.now()
            expires_at = now + timedelta(minutes=CONFIRMATION_TTL_MINUTES)
            conf = OrderConfirmationModel(
                id=str(uuid.uuid4()),
                user_id=user.user_id,
                cart_hash=cart_hash,
                total_amount=view.total_amount,
                requires_high_value_confirm=view.requires_high_value_confirm,
                expires_at=expires_at,
                used_at=None,
                created_at=now,
            )
            db.add(conf)
            db.commit()

        return OrderPreview(
            confirmation_id=conf.id,
            expires_at=ensure_utc(expires_at).isoformat(),
            restaurant=view.restaurant,  # type: ignore[arg-type]
            items=view.items,
            subtotal=view.subtotal,
            delivery_fee=view.delivery_fee,
            total_amount=view.total_amount,
            eta_mins=view.eta_mins,
            delivery_address=user.address,
            requires_high_value_confirm=view.requires_high_value_confirm,
            over_budget=view.over_budget,
        )

    def place_order(
        self, user: AuthUserContext, payload: PlaceOrderInput
    ) -> PlacedOrderResult:
        now = self._clock.now()
        with self._session_factory() as db:
            conf_stmt = select(OrderConfirmationModel).where(
                OrderConfirmationModel.id == payload.confirmation_id,
                OrderConfirmationModel.user_id == user.user_id,
            )
            if db.bind is not None and db.bind.dialect.name == "postgresql":
                conf_stmt = conf_stmt.with_for_update()
            conf = db.execute(conf_stmt).scalar_one_or_none()
            if (
                conf is None
                or conf.used_at is not None
                or now >= ensure_utc(conf.expires_at)
            ):
                raise AppError(
                    code="CONFIRMATION_INVALID_OR_EXPIRED",
                    message="Confirmation ID is missing, invalid, already used, or expired.",
                    status_code=409,
                )

            cart, rest, parts = self._load_cart_parts(db, user.user_id)
            if cart is None or rest is None or not parts:
                raise AppError(
                    code="CART_EMPTY",
                    message="Your cart is empty.",
                    status_code=404,
                )

            view = _build_cart_view(user, rest, parts, self._guardrails)
            current_hash = compute_cart_hash(
                user.user_id,
                rest.id,
                [(d.id, qty, unit_price) for d, qty, unit_price in parts],
                view.total_amount,
            )
            if current_hash != conf.cart_hash:
                raise AppError(
                    code="CONFIRMATION_INVALID_OR_EXPIRED",
                    message="Cart changed since preview_order. Please call preview_order again.",
                    status_code=409,
                )

            # Re-verify guardrails & > ₹2,000 gate inside TX
            self._guardrails.assert_order_placement_allowed(
                user=user,
                restaurant=rest,
                dishes=[d for d, _q, _p in parts],
                total_amount=view.total_amount,
                high_value_confirmed=payload.high_value_confirmed,
            )

            # Atomic compare-and-set consume (safe across concurrent threads on both SQLite & PG)
            consumed = db.execute(
                update(OrderConfirmationModel)
                .where(
                    OrderConfirmationModel.id == conf.id,
                    OrderConfirmationModel.user_id == user.user_id,
                    OrderConfirmationModel.used_at.is_(None),
                )
                .values(used_at=now)
            )
            if consumed.rowcount != 1:
                db.rollback()
                raise AppError(
                    code="CONFIRMATION_INVALID_OR_EXPIRED",
                    message="Confirmation ID has already been consumed.",
                    status_code=409,
                )

            order_id = str(uuid.uuid4())
            order = OrderModel(
                id=order_id,
                user_id=user.user_id,
                restaurant_id=rest.id,
                status="PLACED",
                subtotal=view.subtotal,
                delivery_fee=view.delivery_fee,
                total_amount=view.total_amount,
                eta_mins=view.eta_mins,
                delivery_address=user.address,
                created_at=now,
                updated_at=now,
            )
            db.add(order)
            db.flush()

            for dish, qty, unit_price in parts:
                db.add(
                    OrderItemModel(
                        id=str(uuid.uuid4()),
                        order_id=order_id,
                        dish_id=dish.id,
                        dish_name=dish.name,
                        quantity=qty,
                        unit_price=unit_price,
                    )
                )

            db.add(
                OrderEventModel(
                    order_id=order_id,
                    status="PLACED",
                    message=f"Order placed at {rest.name}.",
                    created_at=now,
                )
            )

            # Clear cart atomically
            db.execute(delete(CartItemModel).where(CartItemModel.cart_id == cart.id))
            cart.restaurant_id = None
            cart.updated_at = now
            db.commit()

        # Post-commit hook to Module 05 simulator
        self._hook.on_order_placed(
            order_id=order_id, user_id=user.user_id, eta_mins=view.eta_mins
        )
        return PlacedOrderResult(
            order_id=order_id,
            status="PLACED",
            eta_mins=view.eta_mins,
            total_amount=view.total_amount,
        )

    def _to_order_status_view(self, db: Session, order: OrderModel) -> OrderStatusView:
        rest = self._catalog.get_restaurant_by_id(order.restaurant_id)
        items = db.execute(
            select(OrderItemModel).where(OrderItemModel.order_id == order.id)
        ).scalars().all()
        events = db.execute(
            select(OrderEventModel)
            .where(OrderEventModel.order_id == order.id)
            .order_by(OrderEventModel.id.asc())
        ).scalars().all()
        return OrderStatusView(
            order_id=order.id,
            restaurant_id=order.restaurant_id,
            restaurant_name=rest.name if rest else order.restaurant_id,
            status=order.status,  # type: ignore[arg-type]
            subtotal=order.subtotal,
            delivery_fee=order.delivery_fee,
            total_amount=order.total_amount,
            eta_mins=order.eta_mins,
            delivery_address=order.delivery_address,
            items=[
                OrderItemView(
                    dish_id=i.dish_id,
                    dish_name=i.dish_name,
                    quantity=i.quantity,
                    unit_price=i.unit_price,
                )
                for i in items
            ],
            timeline=[
                OrderEventView(
                    event_id=e.id,
                    status=e.status,  # type: ignore[arg-type]
                    message=e.message,
                    created_at=ensure_utc(e.created_at).isoformat(),
                )
                for e in events
            ],
            created_at=ensure_utc(order.created_at).isoformat(),
        )

    def track_order(
        self, user: AuthUserContext, order_id: str | None = None
    ) -> OrderStatusView:
        with self._session_factory() as db:
            if order_id is None:
                order = db.execute(
                    select(OrderModel)
                    .where(OrderModel.user_id == user.user_id)
                    .order_by(OrderModel.created_at.desc())
                    .limit(1)
                ).scalar_one_or_none()
            else:
                order = db.execute(
                    select(OrderModel).where(
                        OrderModel.id == order_id,
                        OrderModel.user_id == user.user_id,
                    )
                ).scalar_one_or_none()
            if order is None:
                raise AppError(
                    code="ORDER_NOT_FOUND",
                    message="Order not found.",
                    status_code=404,
                )
            return self._to_order_status_view(db, order)

    def list_orders(self, user: AuthUserContext, limit: int = 20) -> list[OrderStatusView]:
        with self._session_factory() as db:
            orders = (
                db.execute(
                    select(OrderModel)
                    .where(OrderModel.user_id == user.user_id)
                    .order_by(OrderModel.created_at.desc())
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            return [self._to_order_status_view(db, o) for o in orders]

    def cancel_order(self, user: AuthUserContext, order_id: str) -> CancelOrderResult:
        now = self._clock.now()
        with self._session_factory() as db:
            existing = db.execute(
                select(OrderModel).where(
                    OrderModel.id == order_id,
                    OrderModel.user_id == user.user_id,
                )
            ).scalar_one_or_none()
            if existing is None:
                raise AppError(
                    code="ORDER_NOT_FOUND",
                    message="Order not found.",
                    status_code=404,
                )

            updated = db.execute(
                update(OrderModel)
                .where(
                    OrderModel.id == order_id,
                    OrderModel.user_id == user.user_id,
                    OrderModel.status.in_(CANCELLABLE_STATUSES),
                )
                .values(status="CANCELLED", updated_at=now)
            )
            if updated.rowcount != 1:
                db.rollback()
                raise AppError(
                    code="CANNOT_CANCEL_ORDER",
                    message=f"Order cannot be cancelled in status '{existing.status}'.",
                    status_code=409,
                    details={"current_status": existing.status},
                )

            ev = OrderEventModel(
                order_id=order_id,
                status="CANCELLED",
                message="Order cancelled by user.",
                created_at=now,
            )
            db.add(ev)
            db.commit()
            db.refresh(ev)
            event_view = OrderEventView(
                event_id=ev.id,
                status="CANCELLED",
                message=ev.message,
                created_at=ensure_utc(ev.created_at).isoformat(),
            )

        self._hook.on_order_cancelled(
            order_id=order_id, user_id=user.user_id, event=event_view
        )
        return CancelOrderResult(order_id=order_id, status="CANCELLED")

    def get_recent_order_summaries(
        self, user_id: str, limit: int = 5
    ) -> list[OrderPreferenceSummary]:
        with self._session_factory() as db:
            orders = (
                db.execute(
                    select(OrderModel)
                    .where(
                        OrderModel.user_id == user_id,
                        OrderModel.status == "DELIVERED",
                    )
                    .order_by(OrderModel.created_at.desc())
                    .limit(25)
                )
                .scalars()
                .all()
            )
            if not orders:
                return []

            by_rest: dict[str, list[OrderModel]] = {}
            for o in orders:
                by_rest.setdefault(o.restaurant_id, []).append(o)

            summaries: list[OrderPreferenceSummary] = []
            for rest_id, rest_orders in sorted(
                by_rest.items(), key=lambda kv: len(kv[1]), reverse=True
            )[:limit]:
                rest = self._catalog.get_restaurant_by_id(rest_id)
                order_ids = [o.id for o in rest_orders]
                items = db.execute(
                    select(OrderItemModel).where(OrderItemModel.order_id.in_(order_ids))
                ).scalars().all()
                dish_counts = Counter(i.dish_name for i in items)
                avg_total = int(
                    sum(o.total_amount for o in rest_orders) / len(rest_orders)
                )
                summaries.append(
                    OrderPreferenceSummary(
                        restaurant_id=rest_id,
                        restaurant_name=rest.name if rest else rest_id,
                        cuisine=rest.cuisine if rest else "Unknown",
                        order_count=len(rest_orders),
                        favorite_dishes=[name for name, _ in dish_counts.most_common(3)],
                        avg_total=avg_total,
                    )
                )
            return summaries


class InMemoryCartOrderService:
    """In-memory mock implementing ICartOrderService for parallel dev & unit tests."""

    def __init__(
        self,
        catalog: ICatalogService,
        guardrails: IGuardrailService,
        *,
        lifecycle_hook: IOrderLifecycleHook | None = None,
        clock: IClock | None = None,
    ) -> None:
        self._catalog = catalog
        self._guardrails = guardrails
        self._hook = lifecycle_hook or NoOpOrderLifecycleHook()
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()
        self._carts: dict[str, tuple[str | None, dict[str, tuple[int, int]]]] = {}
        self._confirmations: dict[str, dict[str, object]] = {}
        self._orders: dict[str, OrderStatusView] = {}
        self._order_owners: dict[str, str] = {}
        self._event_seq = 0

    def get_cart(self, user: AuthUserContext) -> CartView:
        with self._lock:
            rest_id, items_map = self._carts.get(user.user_id, (None, {}))
            if not rest_id or not items_map:
                return CartView(user_budget=user.default_budget)
            rest = self._catalog.get_restaurant_by_id(rest_id)
            dishes_map = self._catalog.get_dishes_by_ids(list(items_map.keys()))
            parts = [
                (dishes_map[did], qty, price)
                for did, (qty, price) in items_map.items()
                if did in dishes_map
            ]
        return _build_cart_view(user, rest, parts, self._guardrails)

    def mutate_cart(self, user: AuthUserContext, payload: MutateCartInput) -> CartView:
        found = self._catalog.get_dish_with_restaurant(payload.dish_id)
        if found is None:
            raise AppError(code="DISH_NOT_FOUND", message="Dish not found.", status_code=404)
        dish, rest = found
        if payload.mode != "remove" and payload.quantity > 0:
            self._guardrails.assert_cart_action_allowed(user, dish, rest)

        with self._lock:
            rest_id, items_map = self._carts.get(user.user_id, (None, {}))
            items_map = dict(items_map)
            if (
                payload.mode != "remove"
                and payload.quantity > 0
                and rest_id
                and items_map
                and rest_id != rest.id
            ):
                if not payload.replace_cart:
                    raise AppError(
                        code="DIFFERENT_RESTAURANT",
                        message="Cart belongs to a different restaurant.",
                        status_code=409,
                    )
                items_map.clear()
                rest_id = rest.id
            if not rest_id and payload.mode != "remove" and payload.quantity > 0:
                rest_id = rest.id

            if payload.mode == "remove" or (payload.mode == "set" and payload.quantity == 0):
                items_map.pop(dish.id, None)
            elif payload.mode == "set":
                items_map[dish.id] = (payload.quantity, dish.price)
            else:
                prev_qty = items_map.get(dish.id, (0, dish.price))[0]
                items_map[dish.id] = (prev_qty + payload.quantity, dish.price)

            self._carts[user.user_id] = (rest_id if items_map else None, items_map)
        return self.get_cart(user)

    def replace_cart_with_items(
        self,
        user: AuthUserContext,
        restaurant_id: str,
        items: list[tuple[str, int]],
    ) -> CartView:
        rest = self._catalog.get_restaurant_by_id(restaurant_id)
        if rest is None:
            raise AppError(code="RESTAURANT_NOT_FOUND", message="Restaurant not found.", status_code=404)
        if not rest.is_open:
            raise AppError(code="RESTAURANT_CLOSED", message="Restaurant is closed.", status_code=422)
        merged: dict[str, int] = {}
        for dish_id, qty in items:
            if qty > 0:
                merged[dish_id] = merged.get(dish_id, 0) + qty
        dishes_map = self._catalog.get_dishes_by_ids(list(merged.keys()))
        with self._lock:
            self._carts[user.user_id] = (
                restaurant_id,
                {did: (qty, dishes_map[did].price) for did, qty in merged.items()},
            )
        return self.get_cart(user)

    def preview_order(self, user: AuthUserContext) -> OrderPreview:
        view = self.get_cart(user)
        if view.restaurant is None or not view.items:
            raise AppError(code="CART_EMPTY", message="Cart is empty.", status_code=404)
        rest = self._catalog.get_restaurant_by_id(view.restaurant.id)
        assert rest is not None
        dishes_map = self._catalog.get_dishes_by_ids([i.dish_id for i in view.items])
        for i in view.items:
            self._guardrails.assert_cart_action_allowed(user, dishes_map[i.dish_id], rest)
        now = self._clock.now()
        exp = now + timedelta(minutes=CONFIRMATION_TTL_MINUTES)
        cid = str(uuid.uuid4())
        chash = compute_cart_hash(
            user.user_id,
            rest.id,
            [(i.dish_id, i.quantity, i.unit_price) for i in view.items],
            view.total_amount,
        )
        with self._lock:
            self._confirmations[cid] = {
                "user_id": user.user_id,
                "cart_hash": chash,
                "expires_at": exp,
                "used": False,
            }
        return OrderPreview(
            confirmation_id=cid,
            expires_at=ensure_utc(exp).isoformat(),
            restaurant=view.restaurant,
            items=view.items,
            subtotal=view.subtotal,
            delivery_fee=view.delivery_fee,
            total_amount=view.total_amount,
            eta_mins=view.eta_mins,
            delivery_address=user.address,
            requires_high_value_confirm=view.requires_high_value_confirm,
            over_budget=view.over_budget,
        )

    def place_order(
        self, user: AuthUserContext, payload: PlaceOrderInput
    ) -> PlacedOrderResult:
        now = self._clock.now()
        view = self.get_cart(user)
        if view.restaurant is None or not view.items:
            raise AppError(code="CART_EMPTY", message="Cart is empty.", status_code=404)
        rest = self._catalog.get_restaurant_by_id(view.restaurant.id)
        assert rest is not None
        dishes_map = self._catalog.get_dishes_by_ids([i.dish_id for i in view.items])
        chash = compute_cart_hash(
            user.user_id,
            rest.id,
            [(i.dish_id, i.quantity, i.unit_price) for i in view.items],
            view.total_amount,
        )
        with self._lock:
            conf = self._confirmations.get(payload.confirmation_id)
            if (
                conf is None
                or conf["user_id"] != user.user_id
                or conf["used"] is True
                or now >= ensure_utc(conf["expires_at"])  # type: ignore[arg-type]
                or conf["cart_hash"] != chash
            ):
                raise AppError(
                    code="CONFIRMATION_INVALID_OR_EXPIRED",
                    message="Confirmation ID invalid or expired.",
                    status_code=409,
                )
            self._guardrails.assert_order_placement_allowed(
                user=user,
                restaurant=rest,
                dishes=[dishes_map[i.dish_id] for i in view.items],
                total_amount=view.total_amount,
                high_value_confirmed=payload.high_value_confirmed,
            )
            conf["used"] = True
            self._event_seq += 1
            oid = str(uuid.uuid4())
            self._orders[oid] = OrderStatusView(
                order_id=oid,
                restaurant_id=rest.id,
                restaurant_name=rest.name,
                status="PLACED",
                subtotal=view.subtotal,
                delivery_fee=view.delivery_fee,
                total_amount=view.total_amount,
                eta_mins=view.eta_mins,
                delivery_address=user.address,
                items=[
                    OrderItemView(
                        dish_id=i.dish_id,
                        dish_name=i.name,
                        quantity=i.quantity,
                        unit_price=i.unit_price,
                    )
                    for i in view.items
                ],
                timeline=[
                    OrderEventView(
                        event_id=self._event_seq,
                        status="PLACED",
                        message=f"Order placed at {rest.name}.",
                        created_at=ensure_utc(now).isoformat(),
                    )
                ],
                created_at=ensure_utc(now).isoformat(),
            )
            self._order_owners[oid] = user.user_id
            self._carts[user.user_id] = (None, {})
        self._hook.on_order_placed(order_id=oid, user_id=user.user_id, eta_mins=view.eta_mins)
        return PlacedOrderResult(
            order_id=oid, status="PLACED", eta_mins=view.eta_mins, total_amount=view.total_amount
        )

    def track_order(
        self, user: AuthUserContext, order_id: str | None = None
    ) -> OrderStatusView:
        with self._lock:
            if order_id is None:
                user_orders = [
                    o for oid, o in self._orders.items() if self._order_owners.get(oid) == user.user_id
                ]
                if not user_orders:
                    raise AppError(code="ORDER_NOT_FOUND", message="Order not found.", status_code=404)
                return user_orders[-1]
            if self._order_owners.get(order_id) != user.user_id:
                raise AppError(code="ORDER_NOT_FOUND", message="Order not found.", status_code=404)
            return self._orders[order_id]

    def list_orders(self, user: AuthUserContext, limit: int = 20) -> list[OrderStatusView]:
        with self._lock:
            return [
                o for oid, o in reversed(list(self._orders.items()))
                if self._order_owners.get(oid) == user.user_id
            ][:limit]

    def cancel_order(self, user: AuthUserContext, order_id: str) -> CancelOrderResult:
        with self._lock:
            if self._order_owners.get(order_id) != user.user_id:
                raise AppError(code="ORDER_NOT_FOUND", message="Order not found.", status_code=404)
            order = self._orders[order_id]
            if order.status not in CANCELLABLE_STATUSES:
                raise AppError(
                    code="CANNOT_CANCEL_ORDER",
                    message=f"Cannot cancel in status '{order.status}'.",
                    status_code=409,
                )
            self._event_seq += 1
            ev = OrderEventView(
                event_id=self._event_seq,
                status="CANCELLED",
                message="Order cancelled by user.",
                created_at=ensure_utc(self._clock.now()).isoformat(),
            )
            self._orders[order_id] = order.model_copy(
                update={"status": "CANCELLED", "timeline": [*order.timeline, ev]}
            )
        self._hook.on_order_cancelled(order_id=order_id, user_id=user.user_id, event=ev)
        return CancelOrderResult(order_id=order_id, status="CANCELLED")

    def get_recent_order_summaries(
        self, user_id: str, limit: int = 5
    ) -> list[OrderPreferenceSummary]:
        return []
