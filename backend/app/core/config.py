from __future__ import annotations

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./twiggy.db"
    auth_cache_ttl_seconds: int = 30
    auth_cache_max_size: int = 2000
    session_token_ttl_days: int = 7
    eval_token_ttl_hours: int = 24
    auth_rate_limit_per_min: int = 20
    db_statement_timeout_ms: int = 2000
    simulator_step_ms: int = 8000
    cors_origins: str = "http://localhost:3000"
    restaurants_json_path: str = (
        "../../1797832421911-twiggy_genie_v1/twiggy_genie_v1/restaurants.json"
    )
    dishes_json_path: str = (
        "../../1797832421911-twiggy_genie_v1/twiggy_genie_v1/dishes.json"
    )
    auto_seed_catalog: bool = False
    llm_provider: str = "gemini"  # gemini | groq | openrouter
    llm_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    llm_model: str = ""
    weather_enabled: bool = True

    @property
    def resolved_llm_api_key(self) -> str:
        """Resolve API key from Settings (.env) first, matching chosen provider."""
        if self.llm_api_key.strip():
            return self.llm_api_key.strip()
        provider = self.llm_provider.strip().lower()
        provider_map = {
            "gemini": self.gemini_api_key,
            "groq": self.groq_api_key,
            "openrouter": self.openrouter_api_key,
        }
        chosen = provider_map.get(provider, "").strip()
        if chosen:
            return chosen
        for candidate in (
            self.gemini_api_key,
            self.groq_api_key,
            self.openrouter_api_key,
        ):
            if candidate.strip():
                return candidate.strip()
        return ""

    @property
    def normalized_database_url(self) -> str:
        """Normalize legacy postgres:// URLs from cloud hosts to postgresql://."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return "postgresql://" + url[len("postgres://") :]
        return url

    @property
    def is_sqlite(self) -> bool:
        return self.normalized_database_url.startswith("sqlite")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
