from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request, Response, status

from app.core.errors import AppError
from app.modules.auth_and_profile.schemas import (
    AuthResponse,
    AuthUserContext,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    PublicProfile,
    SignupRequest,
    UpdateProfileRequest,
)
from app.modules.auth_and_profile.security import SlidingWindowRateLimiter
from app.modules.auth_and_profile.service import AuthProfileService

router = APIRouter(tags=["auth_and_profile"])


def get_auth_service(request: Request) -> AuthProfileService:
    return request.app.state.auth_service


def get_rate_limiter(request: Request) -> SlidingWindowRateLimiter:
    return request.app.state.auth_rate_limiter


def extract_bearer_token(authorization: str | None = Header(default=None)) -> str:
    if not authorization:
        raise AppError(
            code="MISSING_BEARER_TOKEN",
            message="Missing Authorization: Bearer <token> header.",
            status_code=401,
        )
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AppError(
            code="MISSING_BEARER_TOKEN",
            message="Malformed Authorization header. Expected: Bearer <token>.",
            status_code=401,
        )
    return parts[1].strip()


def require_bearer_user(
    raw_token: str = Depends(extract_bearer_token),
    auth_service: AuthProfileService = Depends(get_auth_service),
) -> AuthUserContext:
    return auth_service.authenticate_bearer(raw_token)


def _enforce_rate_limit(request: Request, limiter: SlidingWindowRateLimiter, bucket: str) -> None:
    client_host = request.client.host if request.client else "unknown"
    allowed, retry_after = limiter.check(f"{bucket}:{client_host}")
    if not allowed:
        raise AppError(
            code="RATE_LIMITED",
            message="Too many authentication attempts. Please retry shortly.",
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )


@router.post(
    "/api/eval/token",
    response_model=EvalTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_eval_token(
    payload: EvalTokenRequest,
    auth_service: AuthProfileService = Depends(get_auth_service),
) -> EvalTokenResponse:
    """Required automated-test contract: provisions an ephemeral user and returns Bearer token."""
    raw_token, _ = auth_service.provision_eval_user(payload)
    return EvalTokenResponse(token=raw_token)


@router.post(
    "/api/auth/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(
    request: Request,
    payload: SignupRequest,
    auth_service: AuthProfileService = Depends(get_auth_service),
    limiter: SlidingWindowRateLimiter = Depends(get_rate_limiter),
) -> AuthResponse:
    _enforce_rate_limit(request, limiter, "signup")
    raw_token, profile = auth_service.signup(payload)
    return AuthResponse(token=raw_token, user=profile)


@router.post("/api/auth/login", response_model=AuthResponse)
def login(
    request: Request,
    payload: LoginRequest,
    auth_service: AuthProfileService = Depends(get_auth_service),
    limiter: SlidingWindowRateLimiter = Depends(get_rate_limiter),
) -> AuthResponse:
    _enforce_rate_limit(request, limiter, "login")
    raw_token, profile = auth_service.login(payload)
    return AuthResponse(token=raw_token, user=profile)


@router.post("/api/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    raw_token: str = Depends(extract_bearer_token),
    auth_service: AuthProfileService = Depends(get_auth_service),
) -> Response:
    auth_service.logout(raw_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/profile", response_model=PublicProfile)
def get_profile(
    user: AuthUserContext = Depends(require_bearer_user),
    auth_service: AuthProfileService = Depends(get_auth_service),
) -> PublicProfile:
    return auth_service.get_profile(user.user_id)


@router.put("/api/profile", response_model=PublicProfile)
def update_profile(
    payload: UpdateProfileRequest,
    user: AuthUserContext = Depends(require_bearer_user),
    auth_service: AuthProfileService = Depends(get_auth_service),
) -> PublicProfile:
    return auth_service.update_profile(user.user_id, payload)
