from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings
from app.core.database import build_engine, init_db
from app.main import create_app
from app.modules.auth_and_profile.constants import CITY_CENTROIDS
from app.modules.auth_and_profile.models import AuthTokenModel, UserModel
from app.modules.auth_and_profile.schemas import EvalTokenRequest
from app.modules.auth_and_profile.security import SlidingWindowRateLimiter
from app.modules.auth_and_profile.service import MockAuthProfileService


class FakeClock:
    def __init__(self, start: datetime) -> None:
        self._current = start

    def now(self) -> datetime:
        return self._current

    def advance(self, delta: timedelta) -> None:
        self._current += delta


@pytest.fixture()
def test_env():
    clock = FakeClock(datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc))
    settings = Settings(
        database_url="sqlite:///:memory:",
        auth_cache_ttl_seconds=300,
        auth_rate_limit_per_min=50,
    )
    engine = build_engine(settings)
    init_db(engine)
    app = create_app(
        settings=settings,
        engine=engine,
        clock=clock,
        auth_rate_limiter=SlidingWindowRateLimiter(max_requests=50, window_seconds=60),
    )
    with TestClient(app) as client:
        yield client, app, clock


def test_ac1_eval_token_contract(test_env):
    client, _app, _clock = test_env
    resp = client.post(
        "/api/eval/token",
        json={
            "diet": "veg",
            "allergens": ["peanut"],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert resp.status_code == 201
    token = resp.json()["token"]
    assert token.startswith("twg_eval_")

    prof = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
    assert prof.status_code == 200
    data = prof.json()
    assert data["diet"] == "veg"
    assert data["allergens"] == ["peanut"]
    assert data["city"] == "Bengaluru"
    assert data["default_budget"] == 500
    assert data["is_eval"] is True
    assert (data["lat"], data["lng"]) == CITY_CENTROIDS["Bengaluru"]


def test_ac2_signup_login_hashing_and_no_leak(test_env):
    client, app, _clock = test_env
    signup_resp = client.post(
        "/api/auth/signup",
        json={
            "email": "Asha@Example.COM",
            "password": "StrongPassword123!",
            "name": "Asha",
            "city": "Mumbai",
            "address": "Bandra West, Mumbai",
            "diet": "jain",
            "allergens": ["dairy"],
            "default_budget": 650,
        },
    )
    assert signup_resp.status_code == 201
    body = signup_resp.json()
    raw_token = body["token"]
    assert "password_hash" not in body["user"]
    assert body["user"]["email"] == "asha@example.com"

    # Duplicate email (case-insensitive) -> 409 EMAIL_ALREADY_EXISTS
    dup_resp = client.post(
        "/api/auth/signup",
        json={
            "email": "asha@example.com",
            "password": "AnotherPassword123!",
            "name": "Asha 2",
            "city": "Mumbai",
            "address": "Andheri West",
            "diet": "veg",
        },
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error_code"] == "EMAIL_ALREADY_EXISTS"

    # Verify DB stores Argon2id hash & SHA-256 token hash only
    with app.state.session_factory() as db:
        user_row = db.execute(select(UserModel)).scalar_one()
        token_row = db.execute(select(AuthTokenModel)).scalar_one()
        assert user_row.password_hash is not None
        assert user_row.password_hash.startswith("$argon2id$")
        assert user_row.password_hash != "StrongPassword123!"
        assert token_row.token_hash == hashlib.sha256(raw_token.encode()).hexdigest()
        assert token_row.token_hash != raw_token

    # Login success & failure
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "asha@example.com", "password": "wrong"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["error_code"] == "INVALID_CREDENTIALS"

    ok_login = client.post(
        "/api/auth/login",
        json={"email": "asha@example.com", "password": "StrongPassword123!"},
    )
    assert ok_login.status_code == 200
    assert ok_login.json()["token"].startswith("twg_live_")


def test_ac3_token_revocation_and_expiry_with_cache(test_env):
    client, _app, clock = test_env
    # Missing header -> 401 MISSING_BEARER_TOKEN
    missing = client.get("/api/profile")
    assert missing.status_code == 401
    assert missing.json()["error_code"] == "MISSING_BEARER_TOKEN"

    # Mint eval token & warm LRU cache
    token = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Delhi", "budget": 400},
    ).json()["token"]
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    # Logout revokes & evicts cache immediately
    out = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert out.status_code == 204
    after_logout = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
    assert after_logout.status_code == 401
    assert after_logout.json()["error_code"] == "INVALID_OR_EXPIRED_TOKEN"

    # Clock expiry rejects even cached token
    token2 = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Pune", "budget": 500},
    ).json()["token"]
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {token2}"}).status_code == 200
    clock.advance(timedelta(hours=25))
    expired = client.get("/api/profile", headers={"Authorization": f"Bearer {token2}"})
    assert expired.status_code == 401
    assert expired.json()["error_code"] == "INVALID_OR_EXPIRED_TOKEN"


def test_ac4_normalization_and_validation(test_env):
    client, _app, _clock = test_env
    resp = client.post(
        "/api/eval/token",
        json={
            "diet": "Vegetarian",
            "allergens": ["Peanuts", "Tree Nuts", "peanuts", "EGGS"],
            "city": "bengaluru",
            "budget": 350,
        },
    )
    assert resp.status_code == 201
    token = resp.json()["token"]
    prof = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"}).json()
    assert prof["diet"] == "veg"
    assert prof["city"] == "Bengaluru"
    assert prof["allergens"] == ["peanut", "tree_nut", "egg"]

    bad_city = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Kolkata", "budget": 300},
    )
    assert bad_city.status_code == 400
    assert bad_city.json()["error_code"] == "VALIDATION_ERROR"


def test_ac5_profile_update_invalidates_cache_immediately(test_env):
    client, app, _clock = test_env
    token = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 500},
    ).json()["token"]

    upd = client.put(
        "/api/profile",
        headers={"Authorization": f"Bearer {token}"},
        json={"allergens": ["Shellfish", "Dairy"], "city": "Chennai"},
    )
    assert upd.status_code == 200
    data = upd.json()
    assert data["allergens"] == ["shellfish", "dairy"]
    assert data["city"] == "Chennai"
    assert (data["lat"], data["lng"]) == CITY_CENTROIDS["Chennai"]

    # Immediate authenticate_bearer call reflects updated profile
    ctx = app.state.auth_service.authenticate_bearer(token)
    assert ctx.allergens == ["shellfish", "dairy"]
    assert ctx.city == "Chennai"


def test_ac6_parallel_eval_token_burst(tmp_path):
    db_file = tmp_path / "burst_test.db"
    settings = Settings(database_url=f"sqlite:///{db_file.as_posix()}")
    engine = build_engine(settings)
    init_db(engine)
    app = create_app(settings=settings, engine=engine)

    with TestClient(app) as client:
        def _provision(i: int) -> str:
            r = client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 400 + i},
            )
            assert r.status_code == 201
            return r.json()["token"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            tokens = list(pool.map(_provision, range(40)))

        user_ids = {app.state.auth_service.authenticate_bearer(t).user_id for t in tokens}
        assert len(tokens) == 40
        assert len(user_ids) == 40


def test_mock_auth_profile_service_works_without_db():
    mock = MockAuthProfileService()
    token, ctx = mock.provision_eval_user(
        EvalTokenRequest(diet="jain", allergens=["gluten"], city="Delhi", budget=450)
    )
    resolved = mock.authenticate_bearer(token)
    assert resolved == ctx
    assert mock.get_user_by_id(ctx.user_id) == ctx


def test_rate_limiter_returns_429_with_retry_after():
    settings = Settings(database_url="sqlite:///:memory:", auth_rate_limit_per_min=2)
    engine = build_engine(settings)
    init_db(engine)
    app = create_app(
        settings=settings,
        engine=engine,
        auth_rate_limiter=SlidingWindowRateLimiter(max_requests=2, window_seconds=60),
    )
    with TestClient(app) as client:
        for _ in range(2):
            r = client.post(
                "/api/auth/login",
                json={"email": "nobody@example.com", "password": "wrongpassword"},
            )
            assert r.status_code == 401
        blocked = client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": "wrongpassword"},
        )
        assert blocked.status_code == 429
        assert blocked.json()["error_code"] == "RATE_LIMITED"
        assert int(blocked.headers["Retry-After"]) >= 1
