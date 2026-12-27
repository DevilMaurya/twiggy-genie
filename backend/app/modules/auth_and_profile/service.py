from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import IClock, SystemClock, ensure_utc
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.modules.auth_and_profile.constants import CITY_CENTROIDS
from app.modules.auth_and_profile.models import AuthTokenModel, UserModel
from app.modules.auth_and_profile.schemas import (
    AuthUserContext,
    EvalTokenRequest,
    LoginRequest,
    PublicProfile,
    SignupRequest,
    UpdateProfileRequest,
)
from app.modules.auth_and_profile.security import (
    Argon2PasswordHasher,
    CSPRNGTokenGenerator,
    IPasswordHasher,
    ITokenGenerator,
    TokenLRUCache,
)


def _to_user_context(user: UserModel) -> AuthUserContext:
    return AuthUserContext(
        user_id=user.id,
        name=user.name,
        city=user.city,  # type: ignore[arg-type]
        address=user.address,
        lat=user.lat,
        lng=user.lng,
        diet=user.diet,  # type: ignore[arg-type]
        allergens=list(user.allergens or []),
        default_budget=user.default_budget,
        is_eval=user.is_eval,
    )


def _to_public_profile(user: UserModel) -> PublicProfile:
    return PublicProfile(
        id=user.id,
        email=user.email,
        name=user.name,
        diet=user.diet,  # type: ignore[arg-type]
        allergens=list(user.allergens or []),
        default_budget=user.default_budget,
        city=user.city,  # type: ignore[arg-type]
        address=user.address,
        lat=user.lat,
        lng=user.lng,
        is_eval=user.is_eval,
    )


class IAuthProfileService(Protocol):
    """Exported contract consumed by Modules 04, 06, 07, 08, 09, 11."""

    def authenticate_bearer(self, raw_token: str) -> AuthUserContext: ...
    def provision_eval_user(
        self, payload: EvalTokenRequest
    ) -> tuple[str, AuthUserContext]: ...
    def get_user_by_id(self, user_id: str) -> AuthUserContext | None: ...


class AuthProfileService:
    """SQLAlchemy-backed auth and profile service (PostgreSQL & SQLite)."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: Settings | None = None,
        password_hasher: IPasswordHasher | None = None,
        token_generator: ITokenGenerator | None = None,
        clock: IClock | None = None,
        cache: TokenLRUCache | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings or get_settings()
        self._hasher = password_hasher or Argon2PasswordHasher()
        self._tokens = token_generator or CSPRNGTokenGenerator()
        self._clock = clock or SystemClock()
        self._cache = cache or TokenLRUCache(
            ttl_seconds=self._settings.auth_cache_ttl_seconds,
            max_size=self._settings.auth_cache_max_size,
        )

    def _mint_token(self, db: Session, user_id: str, token_type: str) -> tuple[str, AuthTokenModel]:
        now = self._clock.now()
        if token_type == "eval":
            prefix = "twg_eval_"
            expires_at = now + timedelta(hours=self._settings.eval_token_ttl_hours)
        else:
            prefix = "twg_live_"
            expires_at = now + timedelta(days=self._settings.session_token_ttl_days)

        raw_token = self._tokens.generate(prefix)
        token_row = AuthTokenModel(
            id=str(uuid.uuid4()),
            token_hash=self._tokens.hash_token(raw_token),
            user_id=user_id,
            token_type=token_type,
            expires_at=expires_at,
            created_at=now,
        )
        db.add(token_row)
        return raw_token, token_row

    def provision_eval_user(self, payload: EvalTokenRequest) -> tuple[str, AuthUserContext]:
        lat, lng = CITY_CENTROIDS[payload.city]
        now = self._clock.now()
        with self._session_factory() as db:
            user = UserModel(
                id=str(uuid.uuid4()),
                email=None,
                password_hash=None,
                name=f"Eval User ({payload.city})",
                diet=payload.diet,
                allergens=list(payload.allergens),
                default_budget=payload.budget,
                city=payload.city,
                address=f"{payload.city} City Center (Default)",
                lat=lat,
                lng=lng,
                is_eval=True,
                created_at=now,
                updated_at=now,
            )
            db.add(user)
            db.flush()
            raw_token, token_row = self._mint_token(db, user.id, "eval")
            db.commit()
            db.refresh(user)
            ctx = _to_user_context(user)
            self._cache.set(token_row.token_hash, ctx, ensure_utc(token_row.expires_at))
            return raw_token, ctx

    def signup(self, payload: SignupRequest) -> tuple[str, PublicProfile]:
        lat, lng = (
            (payload.lat, payload.lng)
            if payload.lat is not None and payload.lng is not None
            else CITY_CENTROIDS[payload.city]
        )
        now = self._clock.now()
        password_hash = self._hasher.hash(payload.password)

        with self._session_factory() as db:
            existing = db.execute(
                select(UserModel.id).where(func.lower(UserModel.email) == payload.email.lower())
            ).scalar_one_or_none()
            if existing is not None:
                raise AppError(
                    code="EMAIL_ALREADY_EXISTS",
                    message="An account with this email already exists.",
                    status_code=409,
                )

            user = UserModel(
                id=str(uuid.uuid4()),
                email=payload.email.lower(),
                password_hash=password_hash,
                name=payload.name.strip(),
                diet=payload.diet,
                allergens=list(payload.allergens),
                default_budget=payload.default_budget,
                city=payload.city,
                address=payload.address.strip(),
                lat=lat,
                lng=lng,
                is_eval=False,
                created_at=now,
                updated_at=now,
            )
            db.add(user)
            try:
                db.flush()
            except IntegrityError as exc:
                db.rollback()
                raise AppError(
                    code="EMAIL_ALREADY_EXISTS",
                    message="An account with this email already exists.",
                    status_code=409,
                ) from exc

            raw_token, token_row = self._mint_token(db, user.id, "session")
            db.commit()
            db.refresh(user)
            self._cache.set(
                token_row.token_hash, _to_user_context(user), ensure_utc(token_row.expires_at)
            )
            return raw_token, _to_public_profile(user)

    def login(self, payload: LoginRequest) -> tuple[str, PublicProfile]:
        with self._session_factory() as db:
            user = db.execute(
                select(UserModel).where(func.lower(UserModel.email) == payload.email.lower())
            ).scalar_one_or_none()
            if user is None or not user.password_hash:
                raise AppError(
                    code="INVALID_CREDENTIALS",
                    message="Invalid email or password.",
                    status_code=401,
                )
            if not self._hasher.verify(user.password_hash, payload.password):
                raise AppError(
                    code="INVALID_CREDENTIALS",
                    message="Invalid email or password.",
                    status_code=401,
                )

            raw_token, token_row = self._mint_token(db, user.id, "session")
            db.commit()
            db.refresh(user)
            self._cache.set(
                token_row.token_hash, _to_user_context(user), ensure_utc(token_row.expires_at)
            )
            return raw_token, _to_public_profile(user)

    def logout(self, raw_token: str) -> None:
        token_hash = self._tokens.hash_token(raw_token)
        now = self._clock.now()
        with self._session_factory() as db:
            token_row = db.execute(
                select(AuthTokenModel).where(AuthTokenModel.token_hash == token_hash)
            ).scalar_one_or_none()
            if token_row is None or token_row.revoked_at is not None:
                self._cache.invalidate_token(token_hash)
                raise AppError(
                    code="INVALID_OR_EXPIRED_TOKEN",
                    message="Token is invalid or has already been revoked.",
                    status_code=401,
                )
            token_row.revoked_at = now
            db.commit()
        self._cache.invalidate_token(token_hash)

    def authenticate_bearer(self, raw_token: str) -> AuthUserContext:
        if not raw_token:
            raise AppError(
                code="MISSING_BEARER_TOKEN",
                message="Missing Authorization Bearer token.",
                status_code=401,
            )

        token_hash = self._tokens.hash_token(raw_token)
        now = self._clock.now()

        cached = self._cache.get(token_hash, now_utc=now)
        if cached is not None:
            return cached

        with self._session_factory() as db:
            row = db.execute(
                select(AuthTokenModel, UserModel)
                .join(UserModel, AuthTokenModel.user_id == UserModel.id)
                .where(AuthTokenModel.token_hash == token_hash)
            ).first()
            if row is None:
                raise AppError(
                    code="INVALID_OR_EXPIRED_TOKEN",
                    message="Bearer token is invalid or expired.",
                    status_code=401,
                )
            token_row, user = row
            if token_row.revoked_at is not None or now >= ensure_utc(token_row.expires_at):
                self._cache.invalidate_token(token_hash)
                raise AppError(
                    code="INVALID_OR_EXPIRED_TOKEN",
                    message="Bearer token is invalid or expired.",
                    status_code=401,
                )
            token_row.last_used_at = now
            db.commit()
            ctx = _to_user_context(user)
            self._cache.set(token_hash, ctx)
            return ctx

    def get_user_by_id(self, user_id: str) -> AuthUserContext | None:
        with self._session_factory() as db:
            user = db.get(UserModel, user_id)
            return _to_user_context(user) if user is not None else None

    def get_profile(self, user_id: str) -> PublicProfile:
        with self._session_factory() as db:
            user = db.get(UserModel, user_id)
            if user is None:
                raise AppError(
                    code="INVALID_OR_EXPIRED_TOKEN",
                    message="User not found.",
                    status_code=401,
                )
            return _to_public_profile(user)

    def update_profile(self, user_id: str, payload: UpdateProfileRequest) -> PublicProfile:
        with self._session_factory() as db:
            user = db.get(UserModel, user_id)
            if user is None:
                raise AppError(
                    code="INVALID_OR_EXPIRED_TOKEN",
                    message="User not found.",
                    status_code=401,
                )

            data = payload.model_dump(exclude_unset=True)
            if "name" in data and data["name"] is not None:
                user.name = data["name"].strip()
            if "address" in data and data["address"] is not None:
                user.address = data["address"].strip()
            if "diet" in data and data["diet"] is not None:
                user.diet = data["diet"]
            if "allergens" in data and data["allergens"] is not None:
                user.allergens = list(data["allergens"])
            if "default_budget" in data and data["default_budget"] is not None:
                user.default_budget = data["default_budget"]

            city_changed = "city" in data and data["city"] is not None and data["city"] != user.city
            if "city" in data and data["city"] is not None:
                user.city = data["city"]

            if "lat" in data and data["lat"] is not None and "lng" in data and data["lng"] is not None:
                user.lat = data["lat"]
                user.lng = data["lng"]
            elif city_changed:
                user.lat, user.lng = CITY_CENTROIDS[user.city]  # type: ignore[index]

            user.updated_at = self._clock.now()
            db.commit()
            db.refresh(user)
            profile = _to_public_profile(user)

        # Synchronously evict all cached entries for this user BEFORE returning 200
        self._cache.invalidate_user(user_id)
        return profile


class MockAuthProfileService:
    """In-memory mock implementing IAuthProfileService for parallel team dev & unit tests."""

    def __init__(self, seed_tokens: dict[str, AuthUserContext] | None = None) -> None:
        self._tokens: dict[str, AuthUserContext] = dict(seed_tokens or {})
        self._users: dict[str, AuthUserContext] = {
            ctx.user_id: ctx for ctx in self._tokens.values()
        }

    def authenticate_bearer(self, raw_token: str) -> AuthUserContext:
        ctx = self._tokens.get(raw_token)
        if ctx is None:
            raise AppError(
                code="INVALID_OR_EXPIRED_TOKEN",
                message="Mock Bearer token not found.",
                status_code=401,
            )
        return ctx

    def provision_eval_user(self, payload: EvalTokenRequest) -> tuple[str, AuthUserContext]:
        lat, lng = CITY_CENTROIDS[payload.city]
        user_id = str(uuid.uuid4())
        token = f"twg_eval_mock_{uuid.uuid4().hex}"
        ctx = AuthUserContext(
            user_id=user_id,
            name=f"Eval User ({payload.city})",
            city=payload.city,
            address=f"{payload.city} City Center (Default)",
            lat=lat,
            lng=lng,
            diet=payload.diet,
            allergens=list(payload.allergens),
            default_budget=payload.budget,
            is_eval=True,
        )
        self._tokens[token] = ctx
        self._users[user_id] = ctx
        return token, ctx

    def get_user_by_id(self, user_id: str) -> AuthUserContext | None:
        return self._users.get(user_id)
