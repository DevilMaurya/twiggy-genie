from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.core.errors import AppError

_PROVIDER_DEFAULTS: dict[str, tuple[str, str, float, float]] = {
    # provider: (base_url, default_model, input_usd_per_1m, output_usd_per_1m)
    "gemini": (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "gemini-3.5-flash-lite",
        0.15,
        0.60,
    ),
    "groq": (
        "https://api.groq.com/openai/v1/chat/completions",
        "llama-3.3-70b-versatile",
        0.59,
        0.79,
    ),
    "openrouter": (
        "https://openrouter.ai/api/v1/chat/completions",
        "google/gemini-2.5-flash",
        0.15,
        0.60,
    ),
}


@dataclass(slots=True)
class LlmToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]
    extra_content: dict[str, Any] | None = None


@dataclass(slots=True)
class LlmResponse:
    text: str = ""
    tool_calls: list[LlmToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class ILlmProvider(Protocol):
    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        timeout_seconds: float = 25.0,
    ) -> LlmResponse: ...


def _to_openai_tools(mcp_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
            },
        }
        for t in mcp_tools
    ]


class OpenAICompatibleLlmProvider:
    """Provider-agnostic adapter supporting Gemini, Groq, and OpenRouter via REST."""

    def __init__(
        self,
        *,
        provider: str = "gemini",
        api_key: str,
        model: str | None = None,
        base_url: str | None = None,
    ) -> None:
        key = provider.strip().lower()
        default_url, default_model, in_rate, out_rate = _PROVIDER_DEFAULTS.get(
            key, _PROVIDER_DEFAULTS["gemini"]
        )
        self._provider = key
        self._api_key = api_key
        self._url = base_url or default_url
        self._model = model or default_model
        self._in_rate = in_rate
        self._out_rate = out_rate

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        timeout_seconds: float = 25.0,
    ) -> LlmResponse:
        if not self._api_key:
            raise AppError(
                code="LLM_NOT_CONFIGURED",
                message=f"No API key configured for LLM provider '{self._provider}'.",
                status_code=503,
            )

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": 0.2,
        }
        if tools:
            payload["tools"] = _to_openai_tools(tools)
            payload["tool_choice"] = "auto"

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = httpx.post(
                self._url,
                headers=headers,
                json=payload,
                timeout=timeout_seconds,
            )
            resp.raise_for_status()
            data = resp.json()
        except httpx.TimeoutException as exc:
            raise AppError(
                code="LLM_UPSTREAM_TIMEOUT",
                message="LLM provider timed out.",
                status_code=504,
            ) from exc
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:300].strip() if exc.response is not None else str(exc)
            raise AppError(
                code="LLM_UPSTREAM_ERROR",
                message=f"LLM provider error ({exc.response.status_code}): {detail}",
                status_code=502,
            ) from exc
        except httpx.HTTPError as exc:
            raise AppError(
                code="LLM_UPSTREAM_ERROR",
                message=f"LLM provider error: {exc}",
                status_code=502,
            ) from exc

        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        raw_calls = msg.get("tool_calls") or []
        parsed_calls: list[LlmToolCall] = []
        for tc in raw_calls:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                args = {}
            parsed_calls.append(
                LlmToolCall(
                    call_id=tc.get("id") or str(uuid.uuid4()),
                    name=fn.get("name", ""),
                    arguments=args,
                    extra_content=tc.get("extra_content"),
                )
            )

        usage = data.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        cost = (in_tok * self._in_rate + out_tok * self._out_rate) / 1_000_000.0
        return LlmResponse(
            text=msg.get("content") or "",
            tool_calls=parsed_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=round(cost, 6),
        )


class ScriptedLlmProvider:
    """Deterministic zero-cost mock LLM provider for unit tests & UI/eval verification."""

    def __init__(self, script: list[LlmResponse]) -> None:
        self._script = list(script)
        self.calls: list[list[dict[str, Any]]] = []

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        timeout_seconds: float = 25.0,
    ) -> LlmResponse:
        self.calls.append(messages)
        if not self._script:
            return LlmResponse(text="Done.")
        return self._script.pop(0)
