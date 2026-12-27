from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import build_engine, init_db
from app.main import create_app
from app.modules.voice_gateway.router import format_for_speech


def test_format_for_speech_strips_markdown_and_urls():
    raw = "Try **Mysore Dosa** `D0001` at https://twiggy.in/menu — *spicy* & crisp!"
    cleaned = format_for_speech(raw)
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "https://" not in cleaned
    assert "Mysore Dosa" in cleaned
    assert "spicy" in cleaned


def test_voice_proxy_returns_501_when_unconfigured():
    settings = Settings(database_url="sqlite:///:memory:", weather_enabled=False)
    engine = build_engine(settings)
    init_db(engine)
    app = create_app(settings=settings, engine=engine)
    with TestClient(app) as client:
        tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        assert client.post("/api/voice/transcribe", headers=hdr).status_code == 501
        assert (
            client.post("/api/voice/synthesize", headers=hdr, json={"text": "Hello"}).status_code
            == 501
        )
