from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse

from app.modules.auth_and_profile.router import require_bearer_user
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.order_simulator_and_events.service import OrderSimulatorService

router = APIRouter(tags=["order_simulator"])


def get_order_simulator(request: Request) -> OrderSimulatorService:
    return request.app.state.order_simulator


@router.get("/api/orders/{order_id}/stream")
async def stream_order_status(
    order_id: str,
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    user: AuthUserContext = Depends(require_bearer_user),
    simulator: OrderSimulatorService = Depends(get_order_simulator),
) -> StreamingResponse:
    """G3 live order tracking SSE stream (Bearer auth + Last-Event-ID replay)."""
    last_id = 0
    if last_event_id_header and last_event_id_header.strip().isdigit():
        last_id = int(last_event_id_header.strip())

    # Validate ownership synchronously before opening SSE stream so 404 returns cleanly
    simulator.load_events_after(order_id=order_id, user_id=user.user_id, last_event_id=last_id)

    async def _event_gen() -> AsyncIterator[str]:
        async for ev in simulator.stream_events(
            order_id=order_id,
            user_id=user.user_id,
            last_event_id=last_id,
        ):
            if ev is None:
                yield ": ping\n\n"
                continue
            payload = json.dumps(ev.model_dump())
            yield f"id: {ev.event_id}\nevent: order_status\ndata: {payload}\n\n"
        yield f'event: stream_end\ndata: {json.dumps({"order_id": order_id})}\n\n'

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )
