from __future__ import annotations

import asyncio
import math
import threading
from collections.abc import AsyncIterator, Callable
from typing import Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import IClock, SystemClock, ensure_utc
from app.core.errors import AppError
from app.modules.cart_and_order_core.models import OrderEventModel, OrderModel
from app.modules.cart_and_order_core.schemas import OrderEventView, OrderStatus
from app.modules.order_simulator_and_events.schemas import OrderStreamEvent

TERMINAL_STATUSES = ("DELIVERED", "CANCELLED")

_NEXT_STATUS: dict[str, tuple[OrderStatus, str, float]] = {
    "PLACED": ("ACCEPTED", "Restaurant has accepted your order.", 0.75),
    "ACCEPTED": ("PREPARING", "Your food is being prepared fresh.", 0.50),
    "PREPARING": ("OUT_FOR_DELIVERY", "Delivery partner is on the way.", 0.25),
    "OUT_FOR_DELIVERY": ("DELIVERED", "Order delivered. Enjoy your meal!", 0.0),
}

_ETA_FACTOR: dict[str, float] = {
    "PLACED": 1.0,
    "ACCEPTED": 0.75,
    "PREPARING": 0.50,
    "OUT_FOR_DELIVERY": 0.25,
    "DELIVERED": 0.0,
    "CANCELLED": 0.0,
}


def _eta_remaining(eta_mins: int, status: str) -> int:
    factor = _ETA_FACTOR.get(status, 0.0)
    return 0 if factor == 0.0 else max(1, int(math.ceil(eta_mins * factor)))


class IOrderSimulatorService(Protocol):
    def on_order_placed(self, *, order_id: str, user_id: str, eta_mins: int) -> None: ...
    def on_order_cancelled(
        self, *, order_id: str, user_id: str, event: OrderEventView
    ) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def advance_once_for_test(self, order_id: str) -> OrderStreamEvent | None: ...
    def stream_events(
        self,
        *,
        order_id: str,
        user_id: str,
        last_event_id: int = 0,
        heartbeat_seconds: float = 15.0,
    ) -> AsyncIterator[OrderStreamEvent | None]: ...


class OrderSimulatorService:
    """Thread-safe lifecycle driver + in-memory SSE pub/sub with DB replay."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        step_ms: int = 8000,
        clock: IClock | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._step_seconds = max(0.01, step_ms / 1000.0)
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()
        self._active_timers: dict[str, threading.Timer] = {}
        self._subscribers: dict[str, set[Callable[[OrderStreamEvent], None]]] = {}
        self._running = False

    def start(self) -> None:
        """Sweep all non-terminal orders and re-arm progression timers."""
        with self._lock:
            self._running = True

        with self._session_factory() as db:
            in_flight = db.execute(
                select(OrderModel.id, OrderModel.status).where(
                    OrderModel.status.notin_(TERMINAL_STATUSES)
                )
            ).all()

        for order_id, status in in_flight:
            self._schedule_next(order_id, expected_prev=status)

    def stop(self) -> None:
        """Cancel all pending timers and clear state cleanly."""
        with self._lock:
            self._running = False
            timers = list(self._active_timers.values())
            self._active_timers.clear()
        for timer in timers:
            timer.cancel()

    def _clear_timer(self, order_id: str) -> None:
        with self._lock:
            timer = self._active_timers.pop(order_id, None)
        if timer is not None:
            timer.cancel()

    def _publish(self, event: OrderStreamEvent) -> None:
        with self._lock:
            callbacks = list(self._subscribers.get(event.order_id, ()))
        for cb in callbacks:
            try:
                cb(event)
            except Exception:
                continue

    def _schedule_next(self, order_id: str, *, expected_prev: str) -> None:
        if expected_prev not in _NEXT_STATUS:
            return
        with self._lock:
            if not self._running:
                return
            old = self._active_timers.pop(order_id, None)
            if old is not None:
                old.cancel()
            timer = threading.Timer(
                self._step_seconds,
                self._on_tick,
                kwargs={"order_id": order_id, "expected_prev": expected_prev},
            )
            timer.daemon = True
            self._active_timers[order_id] = timer
            timer.start()

    def _on_tick(self, *, order_id: str, expected_prev: str) -> None:
        self._clear_timer(order_id)
        event = self._advance_order(order_id, expected_prev=expected_prev)
        if event is not None and event.status not in TERMINAL_STATUSES:
            self._schedule_next(order_id, expected_prev=event.status)

    def _advance_order(
        self, order_id: str, *, expected_prev: str | None = None
    ) -> OrderStreamEvent | None:
        now = self._clock.now()
        with self._session_factory() as db:
            order = db.get(OrderModel, order_id)
            if order is None or order.status in TERMINAL_STATUSES:
                return None
            prev = expected_prev or order.status
            if order.status != prev or prev not in _NEXT_STATUS:
                return None

            next_status, message, _factor = _NEXT_STATUS[prev]
            updated = db.execute(
                update(OrderModel)
                .where(OrderModel.id == order_id, OrderModel.status == prev)
                .values(status=next_status, updated_at=now)
            )
            if updated.rowcount != 1:
                db.rollback()
                return None

            ev = OrderEventModel(
                order_id=order_id,
                status=next_status,
                message=message,
                created_at=now,
            )
            db.add(ev)
            db.commit()
            db.refresh(ev)

            stream_event = OrderStreamEvent(
                event_id=ev.id,
                order_id=order_id,
                status=next_status,
                message=message,
                eta_remaining_mins=_eta_remaining(order.eta_mins, next_status),
                created_at=ensure_utc(ev.created_at).isoformat(),
            )

        self._publish(stream_event)
        return stream_event

    def advance_once_for_test(self, order_id: str) -> OrderStreamEvent | None:
        return self._advance_order(order_id)

    # --- IOrderLifecycleHook callbacks invoked by Module 04 post-commit ---

    def on_order_placed(self, *, order_id: str, user_id: str, eta_mins: int) -> None:
        self._schedule_next(order_id, expected_prev="PLACED")

    def on_order_cancelled(
        self, *, order_id: str, user_id: str, event: OrderEventView
    ) -> None:
        self._clear_timer(order_id)
        self._publish(
            OrderStreamEvent(
                event_id=event.event_id,
                order_id=order_id,
                status="CANCELLED",
                message=event.message,
                eta_remaining_mins=0,
                created_at=event.created_at,
            )
        )

    def load_events_after(
        self, *, order_id: str, user_id: str, last_event_id: int = 0
    ) -> tuple[OrderStatus, int, list[OrderStreamEvent]]:
        with self._session_factory() as db:
            order = db.execute(
                select(OrderModel).where(
                    OrderModel.id == order_id, OrderModel.user_id == user_id
                )
            ).scalar_one_or_none()
            if order is None:
                raise AppError(
                    code="ORDER_NOT_FOUND",
                    message="Order not found.",
                    status_code=404,
                )
            rows = (
                db.execute(
                    select(OrderEventModel)
                    .where(
                        OrderEventModel.order_id == order_id,
                        OrderEventModel.id > last_event_id,
                    )
                    .order_by(OrderEventModel.id.asc())
                )
                .scalars()
                .all()
            )
            events = [
                OrderStreamEvent(
                    event_id=e.id,
                    order_id=order_id,
                    status=e.status,  # type: ignore[arg-type]
                    message=e.message,
                    eta_remaining_mins=_eta_remaining(order.eta_mins, e.status),
                    created_at=ensure_utc(e.created_at).isoformat(),
                )
                for e in rows
            ]
            return order.status, order.eta_mins, events  # type: ignore[return-value]

    async def stream_events(
        self,
        *,
        order_id: str,
        user_id: str,
        last_event_id: int = 0,
        heartbeat_seconds: float = 15.0,
    ) -> AsyncIterator[OrderStreamEvent | None]:
        """Yields replayed + live OrderStreamEvent items (None = heartbeat ping)."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[OrderStreamEvent] = asyncio.Queue()

        def _cb(ev: OrderStreamEvent) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, ev)

        with self._lock:
            self._subscribers.setdefault(order_id, set()).add(_cb)

        try:
            current_status, _eta, replay = self.load_events_after(
                order_id=order_id, user_id=user_id, last_event_id=last_event_id
            )
            seen_ids: set[int] = set()
            for ev in replay:
                seen_ids.add(ev.event_id)
                yield ev
                if ev.status in TERMINAL_STATUSES:
                    return

            if current_status in TERMINAL_STATUSES:
                return

            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                except asyncio.TimeoutError:
                    yield None
                    continue
                if ev.event_id in seen_ids:
                    continue
                seen_ids.add(ev.event_id)
                yield ev
                if ev.status in TERMINAL_STATUSES:
                    return
        finally:
            with self._lock:
                subs = self._subscribers.get(order_id)
                if subs is not None:
                    subs.discard(_cb)
                    if not subs:
                        del self._subscribers[order_id]

    @property
    def active_timer_count(self) -> int:
        with self._lock:
            return len(self._active_timers)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return sum(len(s) for s in self._subscribers.values())


class MockOrderSimulator:
    """In-memory mock for independent testing without timers or PostgreSQL."""

    def __init__(self) -> None:
        self.placed: list[str] = []
        self.cancelled: list[str] = []

    def on_order_placed(self, *, order_id: str, user_id: str, eta_mins: int) -> None:
        self.placed.append(order_id)

    def on_order_cancelled(
        self, *, order_id: str, user_id: str, event: OrderEventView
    ) -> None:
        self.cancelled.append(order_id)

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def advance_once_for_test(self, order_id: str) -> OrderStreamEvent | None:
        return None
