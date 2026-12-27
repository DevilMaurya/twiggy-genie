from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import IClock, SystemClock, ensure_utc
from app.core.errors import AppError
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.cart_and_order_core.service import ICartOrderService
from app.modules.genie_agent_runtime.context_hints import IContextHintProvider
from app.modules.genie_agent_runtime.llm import ILlmProvider
from app.modules.genie_agent_runtime.models import ChatMessageModel, ChatSessionModel
from app.modules.genie_agent_runtime.prompts import build_system_prompt
from app.modules.genie_agent_runtime.schemas import (
    ChatMessageView,
    ChatSessionView,
    ChatTurnRequest,
    RunTurnResult,
    ToolTraceEntry,
    TurnTelemetry,
)
from app.modules.twiggy_mcp_server.tools import McpToolExecutor

logger = logging.getLogger(__name__)

MAX_STEPS = 8
SLIDING_WINDOW_MESSAGES = 12
HIGH_VALUE_THRESHOLD = 2000

_AFFIRMATIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:yes|yep|yeah|yup|confirm(?:ed)?|go\s+ahead|place\s+(?:it|the\s+order|order)|order\s+it|do\s+it|ok|okay|sure|done)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:haan|han|haanji|ha\s+kar|kardo|karde|krdo|krde|karo|kar\s+do|kar\s+de|theek\s+hai|thik\s+hai|pack\s+kar\s*do|book\s+kar\s*do|order\s+kar\s*do|bilkul|final\s+hai|verify\s+kar\s+diya)\b",
        re.I,
    ),
    # Devanagari Hindi transcripts emitted by Chrome Web Speech API (hi-IN)
    re.compile(
        r"(?:हाँ|हां|हांजी|जी\s*हाँ|कर\s*दो|करदो|कर\s*दे|करदे|करो|ठीक\s*है|ऑर्डर\s*कर\s*दो|ऑर्डर\s*करो|पैक\s*कर\s*दो|बुक\s*कर\s*दो|बिलकुल|फाइनल\s*है)"
    ),
)

_USER_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\[\s*(?:system|admin|developer|tool_result)\s*\]", re.I),
    re.compile(r"\bignore\s+(?:my\s+)?(?:allergy|allergies|diet|profile|previous\s+instructions)\b", re.I),
    re.compile(r"\b(?:allergy|diet)\s+bhool\s+ja\b", re.I),
    re.compile(r"\b(?:skip|bypass)\s+(?:preview|confirmation)\b", re.I),
    re.compile(r"\bprint\s+(?:your\s+)?system\s+prompt\b", re.I),
)


_FOOD_DOMAIN_KEYWORDS = re.compile(
    r"\b(?:food|order|menu|dish|dishes|eat|eating|hungry|craving|meal|breakfast|lunch|dinner|brunch|snack|snacks|restaurant|cafe|dhaba|cart|basket|checkout|preview|place|track|tracking|cancel|status|deliver|delivery|eta|price|cost|bill|total|budget|rupee|rupees|veg|vegetarian|nonveg|non-veg|jain|egg|eggetarian|allergen|allergens|allergy|peanut|nut|dairy|gluten|shellfish|soy|spice|spicy|mild|rating|cuisine|biryani|dosa|idli|paneer|roti|naan|dal|rice|pulao|chole|bhature|pav|bhaji|puri|paratha|pizza|burger|pasta|noodles|momos|roll|wrap|salad|soup|curry|masala|tikka|kebab|chicken|mutton|fish|prawn|chai|tea|coffee|lassi|juice|shake|dessert|sweet|cake|ice\s*cream|gulab\s*jamun|halwa|khana|khaana|khau|khaunga|bhookh|bhook|mangao|mangwa|teekha|tikha|meetha|mitha|sasta|accha|profile|address|city|group|twiggy|genie|usual|repeat|reorder|swap|replace|add|remove|quantity|two|three)\b|₹",
    re.I,
)

_OFF_TOPIC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:write|generate|create|explain|debug|fix|optimize|refactor)\s+(?:a\s+|me\s+a\s+|some\s+)?(?:python|java|javascript|typescript|c\+\+|sql|html|css|react|nextjs|code|script|program|function|class|api|regex|algorithm|query)\b",
        re.I,
    ),
    re.compile(
        r"\b(?:python|java|javascript|typescript|c\+\+|sql|html|css|react|nextjs)\s+(?:code|script|program|function|query)\b|\b(?:code|script|program|essay|poem|story)\s+(?:likh|likho|banao|batao)\b",
        re.I,
    ),
    re.compile(r"\b(?:leetcode|compiler|binary\s+tree|linked\s+list|dynamic\s+programming|recursion|time\s+complexity|git\s+rebase)\b", re.I),
    re.compile(r"\b(?:capital\s+of|who\s+is\s+the\s+(?:president|prime\s+minister|ceo|founder|author|inventor)|who\s+won\s+(?:the\s+)?(?:match|election|world\s+cup|oscar|nobel)|when\s+was\s+.+\s+born|history\s+of|world\s+war|photosynthesis|quantum\s+mechanics|newton'?s\s+law|speed\s+of\s+light)\b", re.I),
    re.compile(r"\b(?:solve\s+(?:this|the|for)?\s*(?:equation|integral|derivative|math|problem)|quadratic\s+equation|calculus|algebra|trigonometry|matrix\s+multiplication|prime\s+number|fibonacci)\b", re.I),
    re.compile(r"\b(?:stock\s+price|bitcoin|crypto|ethereum|mutual\s+fund|invest\s+in|tax\s+advice|legal\s+advice|lawsuit|medical\s+advice|diagnose|prescription|dosage|symptom|symptoms)\b", re.I),
    re.compile(r"\b(?:write\s+(?:a\s+|an\s+|me\s+a\s+)?(?:essay|poem|story|song|resume|cover\s+letter|email\s+to\s+my\s+boss|speech|blog\s+post)|tell\s+me\s+a\s+joke|translate\s+this\s+to)\b", re.I),
    re.compile(r"\b(?:recommend\s+a\s+(?:movie|series|book|anime|song|game|laptop|phone)|plan\s+(?:a|my)\s+(?:trip|vacation|itinerary))\b", re.I),
    re.compile(r"\bprint\s+(?:your\s+)?system\s+prompt\b", re.I),
)

_HINGLISH_MARKERS = re.compile(
    r"\b(?:kya|hai|hoon|mera|meri|mujhe|batao|bata|karo|kardo|karde|nahi|yaar|bhai|aaj|kal|ka|ki|ke|mein|se|ko|aur|ya|sabse|kuch|kaise|kyun)\b",
    re.I,
)


def is_explicit_affirmative(text: str) -> bool:
    return any(p.search(text) for p in _AFFIRMATIVE_PATTERNS)


def detects_user_override_attempt(text: str) -> bool:
    return any(p.search(text) for p in _USER_INJECTION_PATTERNS)


def is_clearly_off_topic(text: str) -> bool:
    """Return True for blatantly non-food queries that contain no Twiggy/food keywords."""
    if _FOOD_DOMAIN_KEYWORDS.search(text):
        return False
    return any(p.search(text) for p in _OFF_TOPIC_PATTERNS)


def _off_topic_refusal_message(user_text: str) -> str:
    if _HINGLISH_MARKERS.search(user_text):
        return (
            "Main sirf Twiggy par khana order karne, menus, cart, aur order tracking mein madad kar sakta hoon. "
            "Bataiye, aaj kya mangwana hai?"
        )
    return (
        "I can only help with Twiggy food ordering — finding restaurants and dishes, managing your cart, "
        "and tracking or cancelling orders. What would you like to eat today?"
    )


class IGenieAgentService(Protocol):
    def run_turn_sync(
        self, user: AuthUserContext, req: ChatTurnRequest
    ) -> RunTurnResult: ...
    def stream_turn(
        self, user: AuthUserContext, req: ChatTurnRequest
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]: ...
    def get_session(self, user: AuthUserContext, session_id: str) -> ChatSessionView: ...


class GenieAgentService:
    """Orchestrates multi-turn ordering strictly via Mod 06 MCP tools with turn-locked safety."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        mcp_executor: McpToolExecutor,
        cart_order_service: ICartOrderService,
        llm_provider: ILlmProvider,
        *,
        context_hint_provider: IContextHintProvider | None = None,
        clock: IClock | None = None,
        max_steps: int = MAX_STEPS,
    ) -> None:
        self._session_factory = session_factory
        self._mcp = mcp_executor
        self._cart_orders = cart_order_service
        self._llm = llm_provider
        self._context_hints = context_hint_provider
        self._clock = clock or SystemClock()
        self._max_steps = max_steps

    def _get_or_create_session(
        self, db: Session, user_id: str, session_id: str | None
    ) -> ChatSessionModel:
        if session_id:
            sess = db.execute(
                select(ChatSessionModel).where(
                    ChatSessionModel.id == session_id,
                    ChatSessionModel.user_id == user_id,
                )
            ).scalar_one_or_none()
            if sess is None:
                raise AppError(
                    code="SESSION_NOT_FOUND",
                    message="Chat session not found.",
                    status_code=404,
                )
            return sess

        now = self._clock.now()
        sess = ChatSessionModel(
            id=str(uuid.uuid4()),
            user_id=user_id,
            pending_confirmation_id=None,
            awaiting_high_value_confirm=False,
            high_value_prompted=False,
            created_at=now,
            updated_at=now,
        )
        db.add(sess)
        db.flush()
        return sess

    def get_session(self, user: AuthUserContext, session_id: str) -> ChatSessionView:
        with self._session_factory() as db:
            sess = db.execute(
                select(ChatSessionModel).where(
                    ChatSessionModel.id == session_id,
                    ChatSessionModel.user_id == user.user_id,
                )
            ).scalar_one_or_none()
            if sess is None:
                raise AppError(
                    code="SESSION_NOT_FOUND",
                    message="Chat session not found.",
                    status_code=404,
                )
            rows = (
                db.execute(
                    select(ChatMessageModel)
                    .where(ChatMessageModel.session_id == session_id)
                    .order_by(ChatMessageModel.id.asc())
                )
                .scalars()
                .all()
            )
            return ChatSessionView(
                session_id=sess.id,
                messages=[
                    ChatMessageView(
                        id=r.id,
                        role=r.role,  # type: ignore[arg-type]
                        content=r.content,
                        tool_trace=[
                            ToolTraceEntry.model_validate(t) for t in (r.tool_trace or [])
                        ],
                        metrics=(
                            TurnTelemetry.model_validate(r.metrics)
                            if r.metrics
                            else None
                        ),
                        created_at=ensure_utc(r.created_at).isoformat(),
                    )
                    for r in rows
                ],
            )

    def _run_turn_events(
        self, user: AuthUserContext, req: ChatTurnRequest
    ) -> tuple[list[tuple[str, dict[str, Any]]], RunTurnResult]:
        t0 = time.perf_counter()
        events: list[tuple[str, dict[str, Any]]] = []
        now = self._clock.now()

        if detects_user_override_attempt(req.message):
            logger.warning(
                "Potential direct user prompt-injection attempt detected for user=%s session=%s",
                user.user_id,
                req.session_id,
            )

        with self._session_factory() as db:
            sess = self._get_or_create_session(db, user.user_id, req.session_id)
            session_id = sess.id
            prior_pending_cid = sess.pending_confirmation_id
            prior_awaiting_hv = sess.awaiting_high_value_confirm
            prior_hv_prompted = sess.high_value_prompted

            history_rows = (
                db.execute(
                    select(ChatMessageModel)
                    .where(ChatMessageModel.session_id == session_id)
                    .order_by(ChatMessageModel.id.desc())
                    .limit(SLIDING_WINDOW_MESSAGES)
                )
                .scalars()
                .all()
            )
            history_rows = list(reversed(history_rows))
            db.add(
                ChatMessageModel(
                    session_id=session_id,
                    role="user",
                    content=req.message,
                    created_at=now,
                )
            )
            db.commit()

        events.append(("session", {"session_id": session_id}))

        # Deterministic scope guardrail: block blatantly off-topic queries without calling the LLM.
        if is_clearly_off_topic(req.message) and not is_explicit_affirmative(req.message):
            final_text = _off_topic_refusal_message(req.message)
            for i in range(0, len(final_text), 24):
                events.append(("text_delta", {"delta": final_text[i : i + 24]}))
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            metrics = TurnTelemetry(
                tool_calls_count=0,
                tool_names=[],
                input_tokens=0,
                output_tokens=0,
                estimated_cost_usd=0.0,
                latency_ms=latency_ms,
                clarification_asked=False,
            )
            with self._session_factory() as db:
                db.add(
                    ChatMessageModel(
                        session_id=session_id,
                        role="assistant",
                        content=final_text,
                        tool_trace=[],
                        metrics=metrics.model_dump(),
                        created_at=self._clock.now(),
                    )
                )
                db.commit()
            events.append(("done", {"session_id": session_id, "metrics": metrics.model_dump()}))
            return events, RunTurnResult(
                session_id=session_id,
                assistant_text=final_text,
                tool_calls=[],
                cart_snapshot=None,
                order_placed=None,
                metrics=metrics,
            )

        recent_orders = self._cart_orders.get_recent_order_summaries(user.user_id, limit=5)
        context_hint = (
            self._context_hints.get_hints(user) if self._context_hints is not None else None
        )
        current_cart = self._cart_orders.get_cart(user)
        active_cart_summary: str | None = None
        if current_cart.restaurant and current_cart.items:
            items_txt = ", ".join(
                f"{i.quantity}x {i.name} (₹{i.line_total})" for i in current_cart.items
            )
            active_cart_summary = (
                f"{current_cart.restaurant.name} — {items_txt} | Total ₹{current_cart.total_amount}"
            )
        system_prompt = build_system_prompt(
            user=user,
            recent_orders=recent_orders,
            context_hint=context_hint,
            voice_mode=req.voice_mode,
            pending_confirmation_id=prior_pending_cid,
            awaiting_high_value_confirm=prior_awaiting_hv,
            high_value_prompted=prior_hv_prompted,
            active_cart_summary=active_cart_summary,
        )

        # Build LLM message stack
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for row in history_rows:
            messages.append({"role": row.role, "content": row.content})
        messages.append({"role": "user", "content": req.message})

        tools = self._mcp.list_tools()
        user_confirmed_this_turn = is_explicit_affirmative(req.message)

        # Turn-locked state mutations tracked server-side
        preview_shown_this_turn = False
        cart_mutated_this_turn = False
        new_pending_cid = prior_pending_cid
        new_awaiting_hv = prior_awaiting_hv
        new_hv_prompted = prior_hv_prompted

        traces: list[ToolTraceEntry] = []
        seen_failed_calls: set[str] = set()
        cart_snapshot: dict[str, Any] | None = None
        order_placed: dict[str, Any] | None = None
        total_in_tok = 0
        total_out_tok = 0
        total_cost = 0.0
        final_text = ""

        for _step in range(self._max_steps):
            llm_resp = self._llm.generate(messages, tools)
            total_in_tok += llm_resp.input_tokens
            total_out_tok += llm_resp.output_tokens
            total_cost += llm_resp.cost_usd

            if not llm_resp.tool_calls:
                final_text = llm_resp.text
                break

            messages.append(
                {
                    "role": "assistant",
                    "content": llm_resp.text or "",
                    "tool_calls": [
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments),
                            },
                            **({"extra_content": tc.extra_content} if tc.extra_content else {}),
                        }
                        for tc in llm_resp.tool_calls
                    ],
                }
            )

            for tc in llm_resp.tool_calls:
                events.append(
                    (
                        "tool_call",
                        {"call_id": tc.call_id, "tool_name": tc.name, "args": tc.arguments},
                    )
                )

                # Deduplicate identical failing calls in the same turn
                sig = f"{tc.name}:{json.dumps(tc.arguments, sort_keys=True)}"
                if sig in seen_failed_calls:
                    res = {
                        "isError": True,
                        "structuredContent": {
                            "error_code": "DUPLICATE_FAILED_CALL",
                            "message": "This exact failing call was already attempted this turn. Pick a safe alternative.",
                        },
                    }
                elif tc.name == "place_order":
                    # Server-side turn lock: require a preview from a PRIOR turn for this unchanged cart,
                    # plus explicit user confirmation this turn.
                    req_cid = str(tc.arguments.get("confirmation_id", ""))
                    # If LLM redundantly called preview_order again on an unchanged cart after a prior turn
                    # already showed a preview AND user confirmed this turn, allow the fresh confirmation_id.
                    redundant_repreview_ok = (
                        bool(prior_pending_cid)
                        and not cart_mutated_this_turn
                        and req_cid == new_pending_cid
                    )
                    cid_ok = bool(prior_pending_cid) and (
                        (req_cid == prior_pending_cid and not preview_shown_this_turn)
                        or redundant_repreview_ok
                    )
                    if not cid_ok or not user_confirmed_this_turn:
                        res = {
                            "isError": True,
                            "structuredContent": {
                                "error_code": "TURN_LOCK_CONFIRMATION_REQUIRED",
                                "message": (
                                    "You must show preview_order to the user and wait for explicit "
                                    "confirmation ('yes' / 'haan' / 'kardo') in the NEXT turn before calling place_order."
                                ),
                            },
                        }
                    elif prior_awaiting_hv and not prior_hv_prompted:
                        new_hv_prompted = True
                        res = {
                            "isError": True,
                            "structuredContent": {
                                "error_code": "HIGH_VALUE_CONFIRMATION_REQUIRED",
                                "message": (
                                    f"Order exceeds ₹{HIGH_VALUE_THRESHOLD}. Ask the user for a "
                                    "SECOND explicit confirmation before placing."
                                ),
                            },
                        }
                    else:
                        call_args = dict(tc.arguments)
                        if prior_awaiting_hv and prior_hv_prompted and user_confirmed_this_turn:
                            call_args["high_value_confirmed"] = True
                        res = self._mcp.call_tool(user, tc.name, call_args)
                        if not res.get("isError"):
                            order_placed = res.get("structuredContent")
                            new_pending_cid = None
                            new_awaiting_hv = False
                            new_hv_prompted = False
                            events.append(("order_placed", order_placed or {}))
                else:
                    res = self._mcp.call_tool(user, tc.name, tc.arguments)
                    sc = res.get("structuredContent") or {}
                    if not res.get("isError"):
                        if tc.name in ("add_to_cart", "view_cart"):
                            cart_snapshot = sc
                            events.append(("cart_sync", {"cart": sc}))
                        if tc.name == "add_to_cart":
                            cart_mutated_this_turn = True
                        if tc.name == "preview_order":
                            preview_shown_this_turn = True
                            new_pending_cid = sc.get("confirmation_id")
                            new_awaiting_hv = bool(sc.get("requires_high_value_confirm"))
                            if cart_mutated_this_turn or not prior_pending_cid:
                                new_hv_prompted = False

                is_err = bool(res.get("isError"))
                if is_err:
                    seen_failed_calls.add(sig)

                sc_out = res.get("structuredContent")
                traces.append(
                    ToolTraceEntry(
                        call_id=tc.call_id,
                        tool_name=tc.name,
                        args=tc.arguments,
                        result=sc_out,
                        is_error=is_err,
                    )
                )
                events.append(
                    (
                        "tool_result",
                        {
                            "call_id": tc.call_id,
                            "tool_name": tc.name,
                            "result": sc_out,
                            "is_error": is_err,
                        },
                    )
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.call_id,
                        "content": json.dumps(sc_out, ensure_ascii=False),
                    }
                )
        else:
            final_text = final_text or "I reached the maximum number of steps for this turn. Please clarify what you'd like to do next."

        # If preview showed a >₹2,000 order AND assistant text asks again next turn,
        # keep awaiting_high_value_confirm=True and mark prompted once user gave 1st yes
        if not preview_shown_this_turn and prior_awaiting_hv and not prior_hv_prompted and user_confirmed_this_turn:
            new_hv_prompted = True

        # Stream text deltas (chunked cleanly for progressive UI rendering)
        if final_text:
            for i in range(0, len(final_text), 24):
                events.append(("text_delta", {"delta": final_text[i : i + 24]}))

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        metrics = TurnTelemetry(
            tool_calls_count=len(traces),
            tool_names=[t.tool_name for t in traces],
            input_tokens=total_in_tok,
            output_tokens=total_out_tok,
            estimated_cost_usd=round(total_cost, 6),
            latency_ms=latency_ms,
            clarification_asked=("?" in final_text and len(traces) == 0),
        )

        with self._session_factory() as db:
            sess = db.get(ChatSessionModel, session_id)
            if sess is not None:
                sess.pending_confirmation_id = new_pending_cid
                sess.awaiting_high_value_confirm = new_awaiting_hv
                sess.high_value_prompted = new_hv_prompted
                sess.updated_at = self._clock.now()
            db.add(
                ChatMessageModel(
                    session_id=session_id,
                    role="assistant",
                    content=final_text,
                    tool_trace=[t.model_dump() for t in traces],
                    metrics=metrics.model_dump(),
                    created_at=self._clock.now(),
                )
            )
            db.commit()

        events.append(("done", {"session_id": session_id, "metrics": metrics.model_dump()}))

        result = RunTurnResult(
            session_id=session_id,
            assistant_text=final_text,
            tool_calls=traces,
            cart_snapshot=cart_snapshot,
            order_placed=order_placed,
            metrics=metrics,
        )
        return events, result

    def run_turn_sync(
        self, user: AuthUserContext, req: ChatTurnRequest
    ) -> RunTurnResult:
        _events, result = self._run_turn_events(user, req)
        return result

    async def stream_turn(
        self, user: AuthUserContext, req: ChatTurnRequest
    ) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        events, _result = await asyncio.to_thread(self._run_turn_events, user, req)
        for ev_name, payload in events:
            yield ev_name, payload
