from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Header, Request, status
from fastapi.responses import StreamingResponse

from app.core.errors import AppError
from app.modules.auth_and_profile.router import require_bearer_user
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.cart_and_order_core.schemas import CartView
from app.modules.group_orders.schemas import (
    CreateGroupRequest,
    CreateGroupResponse,
    GroupItemRequest,
    GroupOrderView,
    JoinGroupRequest,
    JoinGroupResponse,
)
from app.modules.group_orders.service import GroupOrderService

router = APIRouter(tags=["group_orders"])


def get_group_service(request: Request) -> GroupOrderService:
    return request.app.state.group_order_service


@router.post("/api/groups", response_model=CreateGroupResponse, status_code=status.HTTP_201_CREATED)
def create_group(
    payload: CreateGroupRequest,
    host: AuthUserContext = Depends(require_bearer_user),
    svc: GroupOrderService = Depends(get_group_service),
) -> CreateGroupResponse:
    return svc.create_group(host, payload)


@router.get("/api/groups/{share_code}", response_model=GroupOrderView)
def get_group(
    share_code: str,
    svc: GroupOrderService = Depends(get_group_service),
) -> GroupOrderView:
    return svc.get_group(share_code)


@router.post(
    "/api/groups/{share_code}/join",
    response_model=JoinGroupResponse,
    status_code=status.HTTP_201_CREATED,
)
def join_group(
    share_code: str,
    payload: JoinGroupRequest,
    svc: GroupOrderService = Depends(get_group_service),
) -> JoinGroupResponse:
    return svc.join_group(share_code, payload)


@router.post("/api/groups/{share_code}/items", response_model=GroupOrderView)
def mutate_group_item(
    share_code: str,
    payload: GroupItemRequest,
    request: Request,
    authorization: str | None = Header(default=None),
    participant_token: str | None = Header(default=None, alias="X-Participant-Token"),
    svc: GroupOrderService = Depends(get_group_service),
) -> GroupOrderView:
    host: AuthUserContext | None = None
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization.split(" ", 1)[1].strip()
        if raw:
            host = request.app.state.auth_service.authenticate_bearer(raw)
    if host is None and not participant_token:
        raise AppError(
            code="UNAUTHORIZED",
            message="Provide either host Bearer token or X-Participant-Token.",
            status_code=401,
        )
    return svc.mutate_item(
        share_code, payload, host=host, participant_token=participant_token
    )


@router.get("/api/groups/{share_code}/stream")
async def stream_group(
    share_code: str,
    svc: GroupOrderService = Depends(get_group_service),
) -> StreamingResponse:
    # Validate existence once before opening stream and pass snapshot to avoid duplicate DB lookup
    initial_view = svc.get_group(share_code)

    async def _gen() -> AsyncIterator[str]:
        async for ev in svc.stream_group(share_code, initial=initial_view):
            if ev is None:
                yield ": ping\n\n"
                continue
            yield f"event: group_updated\ndata: {json.dumps(ev.model_dump())}\n\n"
        yield 'event: stream_end\ndata: {}\n\n'

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/api/groups/{share_code}/checkout", response_model=CartView)
def checkout_group(
    share_code: str,
    host: AuthUserContext = Depends(require_bearer_user),
    svc: GroupOrderService = Depends(get_group_service),
) -> CartView:
    return svc.checkout(share_code, host)


@router.post("/api/groups/{share_code}/cancel", response_model=GroupOrderView)
def cancel_group(
    share_code: str,
    host: AuthUserContext = Depends(require_bearer_user),
    svc: GroupOrderService = Depends(get_group_service),
) -> GroupOrderView:
    return svc.cancel(share_code, host)
