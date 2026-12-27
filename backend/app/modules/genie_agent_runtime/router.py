from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.core.errors import AppError
from app.modules.auth_and_profile.router import require_bearer_user
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.genie_agent_runtime.context_hints import IContextHintProvider
from app.modules.genie_agent_runtime.schemas import (
    ChatSessionView,
    ChatTurnRequest,
    ContextSuggestionHint,
)
from app.modules.genie_agent_runtime.service import IGenieAgentService

logger = logging.getLogger(__name__)
router = APIRouter(tags=["genie_agent"])


def get_genie_service(request: Request) -> IGenieAgentService:
    return request.app.state.genie_service


def get_context_hint_provider(request: Request) -> IContextHintProvider:
    return request.app.state.context_hint_provider


@router.post("/api/chat")
async def chat_stream(
    payload: ChatTurnRequest,
    user: AuthUserContext = Depends(require_bearer_user),
    genie: IGenieAgentService = Depends(get_genie_service),
) -> StreamingResponse:
    """Streaming Genie chat endpoint emitting text_delta, tool traces, cart_sync, error & done."""
    # Validate session ownership before starting HTTP 200 SSE stream
    if payload.session_id:
        genie.get_session(user, payload.session_id)

    async def _gen() -> AsyncIterator[str]:
        try:
            async for ev_name, data in genie.stream_turn(user, payload):
                yield f"event: {ev_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        except AppError as exc:
            err_payload = {
                "error_code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }
            yield f"event: error\ndata: {json.dumps(err_payload, ensure_ascii=False)}\n\n"
        except Exception as exc:
            logger.exception("Unhandled error during /api/chat SSE stream: %s", exc)
            err_payload = {
                "error_code": "CHAT_STREAM_ERROR",
                "message": "An unexpected error occurred while generating a reply.",
                "details": {},
            }
            yield f"event: error\ndata: {json.dumps(err_payload, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/chat/sessions/{session_id}", response_model=ChatSessionView)
def get_chat_session(
    session_id: str,
    user: AuthUserContext = Depends(require_bearer_user),
    genie: IGenieAgentService = Depends(get_genie_service),
) -> ChatSessionView:
    return genie.get_session(user, session_id)


@router.get("/api/suggestions/context", response_model=ContextSuggestionHint)
def get_context_suggestions(
    user: AuthUserContext = Depends(require_bearer_user),
    hints: IContextHintProvider = Depends(get_context_hint_provider),
) -> ContextSuggestionHint:
    """V3 contextual suggestions (IST meal slot + Open-Meteo weather + Indian festivals)."""
    return hints.get_hints(user)
