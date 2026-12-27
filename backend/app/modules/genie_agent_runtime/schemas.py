from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatTurnRequest(BaseModel):
    session_id: str | None = None
    message: str = Field(min_length=1, max_length=2000)
    voice_mode: bool = False  # V2/V3 Hook (Mod 10): concise, speakable prose


class ToolTraceEntry(BaseModel):
    call_id: str
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    is_error: bool = False


class TurnTelemetry(BaseModel):
    tool_calls_count: int = 0
    tool_names: list[str] = Field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    clarification_asked: bool = False


class RunTurnResult(BaseModel):
    session_id: str
    assistant_text: str
    tool_calls: list[ToolTraceEntry] = Field(default_factory=list)
    cart_snapshot: dict[str, Any] | None = None
    order_placed: dict[str, Any] | None = None
    metrics: TurnTelemetry


class ChatMessageView(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    tool_trace: list[ToolTraceEntry] = Field(default_factory=list)
    metrics: TurnTelemetry | None = None
    created_at: str


class ChatSessionView(BaseModel):
    session_id: str
    messages: list[ChatMessageView]


class WeatherHint(BaseModel):
    condition: Literal["rainy", "hot", "cool", "mild"]
    temp_c: float
    source: Literal["open_meteo"] = "open_meteo"


class FestivalHint(BaseModel):
    name: str
    tags: list[str] = Field(default_factory=list)


class ContextSuggestionHint(BaseModel):
    meal_slot: Literal["breakfast", "lunch", "snacks", "dinner", "late_night"]
    weather: WeatherHint | None = None
    festival: FestivalHint | None = None
    suggested_cuisines: list[str] = Field(default_factory=list)
    reason: str
    chips: list[str] = Field(default_factory=list)
