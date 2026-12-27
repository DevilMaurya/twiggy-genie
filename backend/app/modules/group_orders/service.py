from __future__ import annotations

import asyncio
import hashlib
import secrets
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from typing import Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import IClock, SystemClock, ensure_utc
from app.core.errors import AppError
from app.modules.auth_and_profile.constants import CITY_CENTROIDS
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.cart_and_order_core.schemas import CartView
from app.modules.cart_and_order_core.service import ICartOrderService
from app.modules.catalog_and_seeder.service import ICatalogService
from app.modules.group_orders.models import (
    GroupItemModel,
    GroupOrderModel,
    GroupParticipantModel,
)
from app.modules.group_orders.schemas import (
    CreateGroupRequest,
    CreateGroupResponse,
    GroupItemRequest,
    GroupItemView,
    GroupOrderView,
    GroupParticipantView,
    JoinGroupRequest,
    JoinGroupResponse,
)
from app.modules.guardrails_and_sanitization.service import (
    HIGH_VALUE_THRESHOLD_RUPEES,
    IGuardrailService,
)

MAX_PARTICIPANTS = 25


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _share_code() -> str:
    # 96-bit CSPRNG URL-safe code (16 chars)
    return secrets.token_urlsafe(12)


class IGroupOrderService(Protocol):
    def create_group(
        self, host: AuthUserContext, payload: CreateGroupRequest
    ) -> CreateGroupResponse: ...
    def get_group(self, share_code: str) -> GroupOrderView: ...
    def join_group(
        self, share_code: str, payload: JoinGroupRequest
    ) -> JoinGroupResponse: ...
    def mutate_item(
        self,
        share_code: str,
        payload: GroupItemRequest,
        *,
        host: AuthUserContext | None = None,
        participant_token: str | None = None,
    ) -> GroupOrderView: ...
    def checkout(self, share_code: str, host: AuthUserContext) -> CartView: ...
    def cancel(self, share_code: str, host: AuthUserContext) -> GroupOrderView: ...


class GroupOrderService:
    """SQLAlchemy-backed shared-link group order service with live SSE updates."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        catalog: ICatalogService,
        guardrails: IGuardrailService,
        cart_orders: ICartOrderService,
        *,
        clock: IClock | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._catalog = catalog
        self._guardrails = guardrails
        self._cart_orders = cart_orders
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()
        self._subscribers: dict[str, set[Callable[[GroupOrderView], None]]] = {}

    def _publish(self, view: GroupOrderView) -> None:
        with self._lock:
            cbs = list(self._subscribers.get(view.share_code, ()))
        for cb in cbs:
            try:
                cb(view)
            except Exception:
                continue

    def _load_active_group(self, db: Session, share_code: str) -> GroupOrderModel:
        grp = db.execute(
            select(GroupOrderModel).where(GroupOrderModel.share_code == share_code)
        ).scalar_one_or_none()
        if grp is None or self._clock.now() >= ensure_utc(grp.expires_at):
            raise AppError(
                code="GROUP_NOT_FOUND_OR_EXPIRED",
                message="Group order link is invalid or expired.",
                status_code=404,
            )
        return grp

    def _build_view(self, db: Session, grp: GroupOrderModel) -> GroupOrderView:
        parts = db.execute(
            select(GroupParticipantModel)
            .where(GroupParticipantModel.group_id == grp.id)
            .order_by(GroupParticipantModel.created_at.asc())
        ).scalars().all()
        items = db.execute(
            select(GroupItemModel).where(GroupItemModel.group_id == grp.id)
        ).scalars().all()

        part_map = {p.id: p for p in parts}
        dishes_map = self._catalog.get_dishes_by_ids([i.dish_id for i in items])
        rest = (
            self._catalog.get_restaurant_by_id(grp.restaurant_id)
            if grp.restaurant_id
            else None
        )

        item_views: list[GroupItemView] = []
        total = 0
        for item in items:
            p = part_map.get(item.participant_id)
            d = dishes_map.get(item.dish_id)
            line_total = item.unit_price * item.quantity
            total += line_total
            item_views.append(
                GroupItemView(
                    participant_id=item.participant_id,
                    participant_name=p.display_name if p else "Guest",
                    dish_id=item.dish_id,
                    dish_name=d.name if d else item.dish_id,
                    quantity=item.quantity,
                    unit_price=item.unit_price,
                    line_total=line_total,
                )
            )

        return GroupOrderView(
            group_id=grp.id,
            share_code=grp.share_code,
            city=grp.city,
            restaurant_id=grp.restaurant_id,
            restaurant_name=rest.name if rest else None,
            status=grp.status,  # type: ignore[arg-type]
            expires_at=ensure_utc(grp.expires_at).isoformat(),
            participants=[
                GroupParticipantView(
                    id=p.id,
                    display_name=p.display_name,
                    diet=p.diet,  # type: ignore[arg-type]
                    is_host=(p.user_id == grp.host_user_id),
                )
                for p in parts
            ],
            items=item_views,
            total_amount=total,
            requires_high_value_confirm=(total > HIGH_VALUE_THRESHOLD_RUPEES),
        )

    def create_group(
        self, host: AuthUserContext, payload: CreateGroupRequest
    ) -> CreateGroupResponse:
        if payload.restaurant_id:
            rest = self._catalog.get_restaurant_by_id(payload.restaurant_id)
            if rest is None:
                raise AppError(
                    code="RESTAURANT_NOT_FOUND",
                    message=f"Restaurant '{payload.restaurant_id}' not found.",
                    status_code=404,
                )
            if not rest.is_open:
                raise AppError(
                    code="RESTAURANT_CLOSED",
                    message=f"{rest.name} is currently closed.",
                    status_code=422,
                )

        now = self._clock.now()
        exp = now + timedelta(minutes=payload.ttl_minutes)
        code = _share_code()
        grp_id = str(uuid.uuid4())
        with self._session_factory() as db:
            grp = GroupOrderModel(
                id=grp_id,
                share_code=code,
                host_user_id=host.user_id,
                city=host.city,
                restaurant_id=payload.restaurant_id,
                status="OPEN",
                expires_at=exp,
                created_at=now,
                updated_at=now,
            )
            db.add(grp)
            db.flush()
            # Auto-enroll host as participant
            db.add(
                GroupParticipantModel(
                    id=str(uuid.uuid4()),
                    group_id=grp_id,
                    user_id=host.user_id,
                    display_name=host.name,
                    token_hash=_hash_token(f"host:{grp_id}:{host.user_id}"),
                    diet=host.diet,
                    allergens=list(host.allergens),
                    created_at=now,
                )
            )
            db.commit()

        return CreateGroupResponse(
            group_id=grp_id,
            share_code=code,
            share_url=f"/group/{code}",
            status="OPEN",
            expires_at=ensure_utc(exp).isoformat(),
        )

    def get_group(self, share_code: str) -> GroupOrderView:
        with self._session_factory() as db:
            grp = self._load_active_group(db, share_code)
            return self._build_view(db, grp)

    def join_group(
        self, share_code: str, payload: JoinGroupRequest
    ) -> JoinGroupResponse:
        now = self._clock.now()
        raw_tok = f"twg_grp_{secrets.token_urlsafe(24)}"
        with self._session_factory() as db:
            grp = self._load_active_group(db, share_code)
            if grp.status != "OPEN":
                raise AppError(
                    code="GROUP_NOT_OPEN",
                    message=f"Group order is '{grp.status}' and cannot accept new participants.",
                    status_code=409,
                )
            count = len(
                db.execute(
                    select(GroupParticipantModel.id).where(
                        GroupParticipantModel.group_id == grp.id
                    )
                )
                .scalars()
                .all()
            )
            if count >= MAX_PARTICIPANTS:
                raise AppError(
                    code="GROUP_FULL",
                    message=f"Group order has reached the max of {MAX_PARTICIPANTS} participants.",
                    status_code=409,
                )
            part = GroupParticipantModel(
                id=str(uuid.uuid4()),
                group_id=grp.id,
                user_id=None,
                display_name=payload.display_name.strip(),
                token_hash=_hash_token(raw_tok),
                diet=payload.diet,
                allergens=list(payload.allergens),
                created_at=now,
            )
            db.add(part)
            db.commit()
            view = self._build_view(db, grp)

        self._publish(view)
        return JoinGroupResponse(
            participant_id=part.id,
            participant_token=raw_tok,
            display_name=part.display_name,
            diet=part.diet,  # type: ignore[arg-type]
            allergens=list(part.allergens or []),
        )

    def mutate_item(
        self,
        share_code: str,
        payload: GroupItemRequest,
        *,
        host: AuthUserContext | None = None,
        participant_token: str | None = None,
    ) -> GroupOrderView:
        found = self._catalog.get_dish_with_restaurant(payload.dish_id)
        if found is None:
            raise AppError(code="DISH_NOT_FOUND", message="Dish not found.", status_code=404)
        dish, rest = found

        now = self._clock.now()
        with self._session_factory() as db:
            grp = self._load_active_group(db, share_code)
            if grp.status != "OPEN":
                raise AppError(
                    code="GROUP_NOT_OPEN",
                    message=f"Group order is '{grp.status}' and cannot be edited.",
                    status_code=409,
                )

            # Resolve participant (guest token or host)
            part: GroupParticipantModel | None = None
            if participant_token:
                part = db.execute(
                    select(GroupParticipantModel).where(
                        GroupParticipantModel.group_id == grp.id,
                        GroupParticipantModel.token_hash == _hash_token(participant_token),
                    )
                ).scalar_one_or_none()
            elif host is not None and host.user_id == grp.host_user_id:
                part = db.execute(
                    select(GroupParticipantModel).where(
                        GroupParticipantModel.group_id == grp.id,
                        GroupParticipantModel.user_id == host.user_id,
                    )
                ).scalar_one_or_none()

            if part is None:
                raise AppError(
                    code="UNAUTHORIZED",
                    message="Valid host Bearer token or participant token required.",
                    status_code=401,
                )

            # Enforce Module 03 guardrails against the CONTRIBUTOR's profile
            if payload.mode != "remove" and payload.quantity > 0:
                lat, lng = CITY_CENTROIDS.get(grp.city, (12.97, 77.59))  # type: ignore[arg-type]
                contributor_ctx = AuthUserContext(
                    user_id=part.id,
                    name=part.display_name,
                    city=grp.city,  # type: ignore[arg-type]
                    address="Group Order",
                    lat=lat,
                    lng=lng,
                    diet=part.diet,  # type: ignore[arg-type]
                    allergens=list(part.allergens or []),
                    default_budget=500,
                    is_eval=True,
                )
                self._guardrails.assert_cart_action_allowed(contributor_ctx, dish, rest)

                if grp.restaurant_id is None:
                    grp.restaurant_id = rest.id
                elif grp.restaurant_id != rest.id:
                    raise AppError(
                        code="DIFFERENT_RESTAURANT",
                        message="Group order is already locked to a different restaurant.",
                        status_code=409,
                    )

            existing = db.execute(
                select(GroupItemModel).where(
                    GroupItemModel.group_id == grp.id,
                    GroupItemModel.participant_id == part.id,
                    GroupItemModel.dish_id == dish.id,
                )
            ).scalar_one_or_none()

            if payload.mode == "remove" or (payload.mode == "set" and payload.quantity == 0):
                if existing is not None:
                    db.delete(existing)
            elif payload.mode == "set":
                if existing is not None:
                    existing.quantity = payload.quantity
                    existing.unit_price = dish.price
                else:
                    db.add(
                        GroupItemModel(
                            id=str(uuid.uuid4()),
                            group_id=grp.id,
                            participant_id=part.id,
                            dish_id=dish.id,
                            quantity=payload.quantity,
                            unit_price=dish.price,
                            updated_at=now,
                        )
                    )
            else:
                new_qty = (existing.quantity if existing else 0) + payload.quantity
                if new_qty > 20:
                    raise AppError(
                        code="VALIDATION_ERROR",
                        message="Max 20 per dish per participant in a group order.",
                        status_code=400,
                    )
                if existing is not None:
                    existing.quantity = new_qty
                    existing.unit_price = dish.price
                else:
                    db.add(
                        GroupItemModel(
                            id=str(uuid.uuid4()),
                            group_id=grp.id,
                            participant_id=part.id,
                            dish_id=dish.id,
                            quantity=new_qty,
                            unit_price=dish.price,
                            updated_at=now,
                        )
                    )
            grp.updated_at = now
            db.commit()
            view = self._build_view(db, grp)

        self._publish(view)
        return view

    def checkout(self, share_code: str, host: AuthUserContext) -> CartView:
        now = self._clock.now()
        with self._session_factory() as db:
            grp = self._load_active_group(db, share_code)
            if grp.host_user_id != host.user_id:
                raise AppError(
                    code="HOST_ONLY_ACTION",
                    message="Only the group order host can check out.",
                    status_code=403,
                )
            if grp.status != "OPEN":
                raise AppError(
                    code="GROUP_NOT_OPEN",
                    message=f"Group order is already '{grp.status}'.",
                    status_code=409,
                )

            locked = db.execute(
                update(GroupOrderModel)
                .where(GroupOrderModel.id == grp.id, GroupOrderModel.status == "OPEN")
                .values(status="LOCKED", updated_at=now)
            )
            if locked.rowcount != 1:
                db.rollback()
                raise AppError(code="GROUP_NOT_OPEN", message="Group order already locked.", status_code=409)

            items = db.execute(
                select(GroupItemModel).where(GroupItemModel.group_id == grp.id)
            ).scalars().all()
            if not grp.restaurant_id or not items:
                db.rollback()
                raise AppError(code="CART_EMPTY", message="Group order has no items.", status_code=404)

            merged_items = [(i.dish_id, i.quantity) for i in items]
            restaurant_id = grp.restaurant_id
            db.commit()

        # Import into host's Mod 04 cart (reuses preview_order -> place_order -> >₹2,000 gate)
        cart_view = self._cart_orders.replace_cart_with_items(host, restaurant_id, merged_items)

        with self._session_factory() as db:
            grp = db.get(GroupOrderModel, grp.id)
            if grp is not None:
                grp.status = "CHECKED_OUT"
                grp.updated_at = self._clock.now()
                db.commit()
                view = self._build_view(db, grp)
                self._publish(view)

        return cart_view

    def cancel(self, share_code: str, host: AuthUserContext) -> GroupOrderView:
        now = self._clock.now()
        with self._session_factory() as db:
            grp = self._load_active_group(db, share_code)
            if grp.host_user_id != host.user_id:
                raise AppError(
                    code="HOST_ONLY_ACTION",
                    message="Only the group order host can cancel.",
                    status_code=403,
                )
            grp.status = "CANCELLED"
            grp.updated_at = now
            db.commit()
            view = self._build_view(db, grp)
        self._publish(view)
        return view

    async def stream_group(
        self,
        share_code: str,
        heartbeat_seconds: float = 15.0,
        *,
        initial: GroupOrderView | None = None,
    ) -> AsyncIterator[GroupOrderView | None]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[GroupOrderView] = asyncio.Queue()

        def _cb(v: GroupOrderView) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, v)

        with self._lock:
            self._subscribers.setdefault(share_code, set()).add(_cb)

        try:
            first = initial if initial is not None else self.get_group(share_code)
            yield first
            if first.status in ("CHECKED_OUT", "CANCELLED"):
                return
            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                except asyncio.TimeoutError:
                    yield None
                    continue
                yield ev
                if ev.status in ("CHECKED_OUT", "CANCELLED"):
                    return
        finally:
            with self._lock:
                subs = self._subscribers.get(share_code)
                if subs is not None:
                    subs.discard(_cb)
                    if not subs:
                        del self._subscribers[share_code]
