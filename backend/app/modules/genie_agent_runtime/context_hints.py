from __future__ import annotations

import json
import threading
import time
from datetime import timedelta, timezone
from pathlib import Path
from typing import Literal, Protocol

import httpx

from app.core.clock import IClock, SystemClock
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.genie_agent_runtime.schemas import (
    ContextSuggestionHint,
    FestivalHint,
    WeatherHint,
)

IST = timezone(timedelta(hours=5, minutes=30))
_DEFAULT_FESTIVALS_PATH = Path(__file__).with_name("festivals.json")


class IContextHintProvider(Protocol):
    def get_hints(self, user: AuthUserContext) -> ContextSuggestionHint: ...


def _meal_slot_for_ist_hour(
    hour: int,
) -> tuple[Literal["breakfast", "lunch", "snacks", "dinner", "late_night"], list[str], str]:
    if 6 <= hour < 11:
        return "breakfast", ["South Indian", "Healthy"], "Fresh morning breakfast picks"
    if 11 <= hour < 16:
        return "lunch", ["North Indian", "Biryani", "South Indian"], "Quick midday lunch options"
    if 16 <= hour < 19:
        return "snacks", ["Street Food", "Chinese", "Desserts"], "Evening snack-time cravings"
    if 19 <= hour < 23:
        return "dinner", ["North Indian", "Biryani", "Chinese"], "Comforting dinner favourites"
    return "late_night", ["Biryani", "Chinese", "Street Food"], "Late-night bites still open"


def _classify_wmo_weather(temp_c: float, weather_code: int) -> Literal["rainy", "hot", "cool", "mild"]:
    # Open-Meteo WMO rain/drizzle/thunderstorm codes
    if weather_code in set(range(51, 68)) | set(range(80, 83)) | {95, 96, 99}:
        return "rainy"
    if temp_c >= 33.0:
        return "hot"
    if temp_c <= 20.0:
        return "cool"
    return "mild"


class ContextHintProvider:
    """Stateless V3 context engine: IST meal slot + cached Open-Meteo + static Indian festivals."""

    def __init__(
        self,
        *,
        clock: IClock | None = None,
        festivals_path: Path | None = None,
        weather_enabled: bool = True,
        weather_timeout_seconds: float = 1.5,
        weather_cache_ttl_seconds: int = 900,
        weather_fetcher: httpx.Client | None = None,
    ) -> None:
        self._clock = clock or SystemClock()
        self._weather_enabled = weather_enabled
        self._weather_timeout = weather_timeout_seconds
        self._weather_ttl = weather_cache_ttl_seconds
        self._client = weather_fetcher
        self._lock = threading.Lock()
        self._weather_cache: dict[str, tuple[float, WeatherHint | None]] = {}

        f_path = festivals_path or _DEFAULT_FESTIVALS_PATH
        try:
            self._festivals: dict[str, dict[str, object]] = json.loads(
                f_path.read_text(encoding="utf-8")
            )
        except Exception:
            self._festivals = {}

    def _fetch_weather(self, city: str, lat: float, lng: float) -> WeatherHint | None:
        if not self._weather_enabled:
            return None

        now_mono = time.monotonic()
        with self._lock:
            cached = self._weather_cache.get(city)
            if cached is not None and now_mono < cached[0]:
                return cached[1]

        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lng}&current=temperature_2m,weather_code"
        )
        hint: WeatherHint | None = None
        try:
            if self._client is not None:
                resp = self._client.get(url, timeout=self._weather_timeout)
            else:
                resp = httpx.get(url, timeout=self._weather_timeout)
            if resp.status_code == 200:
                current = resp.json().get("current", {})
                temp = float(current["temperature_2m"])
                code = int(current["weather_code"])
                hint = WeatherHint(condition=_classify_wmo_weather(temp, code), temp_c=round(temp, 1))
        except Exception:
            # Silent degradation to IST time-of-day + festival calendar
            hint = None

        with self._lock:
            self._weather_cache[city] = (now_mono + self._weather_ttl, hint)
        return hint

    def get_hints(self, user: AuthUserContext) -> ContextSuggestionHint:
        ist_now = self._clock.now().astimezone(IST)
        meal_slot, cuisines, reason = _meal_slot_for_ist_hour(ist_now.hour)
        cuisines = list(cuisines)
        chips: list[str] = []

        # Festival lookup (MM-DD)
        mmdd = ist_now.strftime("%m-%d")
        festival_hint: FestivalHint | None = None
        fest_raw = self._festivals.get(mmdd)
        if fest_raw:
            fname = str(fest_raw.get("name", ""))
            tags = [str(t) for t in (fest_raw.get("tags") or [])]  # type: ignore[union-attr]
            fest_cuisines = [str(c) for c in (fest_raw.get("cuisines") or [])]  # type: ignore[union-attr]
            festival_hint = FestivalHint(name=fname, tags=tags)
            for fc in reversed(fest_cuisines):
                if fc not in cuisines:
                    cuisines.insert(0, fc)
            reason = f"{fname} special — festive favourites"
            chips.append(f"{fname} special under ₹{user.default_budget}")

        # Optional weather lookup (cached 15 min, 1.5s timeout)
        weather = self._fetch_weather(user.city, user.lat, user.lng)
        if weather is not None:
            if weather.condition == "rainy":
                for c in ("Street Food", "Biryani"):
                    if c not in cuisines:
                        cuisines.insert(0, c)
                reason = f"Rainy {meal_slot.replace('_', ' ')} in {user.city} — warm comfort food"
                chips.append(f"Rainy {meal_slot.replace('_', ' ')} spicy snacks")
            elif weather.condition == "hot":
                for c in ("Healthy", "Desserts"):
                    if c not in cuisines:
                        cuisines.insert(0, c)
                reason = f"Warm {weather.temp_c}°C in {user.city} — light & cool picks"
                chips.append(f"Light cool {meal_slot.replace('_', ' ')} under ₹{user.default_budget}")
            elif weather.condition == "cool":
                for c in ("North Indian", "Biryani"):
                    if c not in cuisines:
                        cuisines.insert(0, c)
                reason = f"Cool {weather.temp_c}°C in {user.city} — hearty warm dishes"
                chips.append(f"Warm biryani under ₹{user.default_budget}")

        chips.append(f"Quick {meal_slot.replace('_', ' ')} in 30 mins")
        chips.append(f"Best {cuisines[0]} under ₹{user.default_budget}")
        chips.append("Kuch teekha under ₹300")

        return ContextSuggestionHint(
            meal_slot=meal_slot,
            weather=weather,
            festival=festival_hint,
            suggested_cuisines=cuisines[:4],
            reason=reason,
            chips=chips[:4],
        )
