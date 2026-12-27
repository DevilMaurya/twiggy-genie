from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.auth_and_profile.constants import (
    DietType,
    SupportedCity,
    normalize_allergens,
    normalize_city,
    normalize_diet,
)


@dataclass(frozen=True, slots=True)
class AuthUserContext:
    """Verified user context passed into downstream modules (never contains raw tokens)."""

    user_id: str
    name: str
    city: SupportedCity
    address: str
    lat: float
    lng: float
    diet: DietType
    allergens: list[str]
    default_budget: int
    is_eval: bool


class PublicProfile(BaseModel):
    """Public profile response schema (never exposes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str | None = None
    name: str
    diet: DietType
    allergens: list[str]
    default_budget: int
    city: SupportedCity
    address: str
    lat: float
    lng: float
    is_eval: bool

    @classmethod
    def from_context(cls, ctx: AuthUserContext, email: str | None = None) -> PublicProfile:
        return cls(
            id=ctx.user_id,
            email=email,
            name=ctx.name,
            diet=ctx.diet,
            allergens=list(ctx.allergens),
            default_budget=ctx.default_budget,
            city=ctx.city,
            address=ctx.address,
            lat=ctx.lat,
            lng=ctx.lng,
            is_eval=ctx.is_eval,
        )


class EvalTokenRequest(BaseModel):
    """Required contract for POST /api/eval/token."""

    diet: DietType
    allergens: list[str] = Field(default_factory=list)
    city: SupportedCity
    budget: int = Field(default=500, gt=0, le=100_000)

    @field_validator("diet", mode="before")
    @classmethod
    def _norm_diet(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("diet must be a string")
        return normalize_diet(v)

    @field_validator("city", mode="before")
    @classmethod
    def _norm_city(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("city must be a string")
        return normalize_city(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def _norm_allergens(cls, v: object) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("allergens must be a list of strings")
        return normalize_allergens([str(x) for x in v])


class EvalTokenResponse(BaseModel):
    token: str


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    city: SupportedCity
    address: str = Field(min_length=3, max_length=500)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    diet: DietType
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = Field(default=500, gt=0, le=100_000)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
            raise ValueError("Invalid email address")
        return cleaned

    @field_validator("diet", mode="before")
    @classmethod
    def _norm_diet(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("diet must be a string")
        return normalize_diet(v)

    @field_validator("city", mode="before")
    @classmethod
    def _norm_city(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("city must be a string")
        return normalize_city(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def _norm_allergens(cls, v: object) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("allergens must be a list of strings")
        return normalize_allergens([str(x) for x in v])

    @model_validator(mode="after")
    def _coords_pair(self) -> SignupRequest:
        if (self.lat is None) ^ (self.lng is None):
            raise ValueError("Both lat and lng must be provided together")
        return self


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        return v.strip().lower()


class AuthResponse(BaseModel):
    token: str
    user: PublicProfile


class UpdateProfileRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    city: SupportedCity | None = None
    address: str | None = Field(default=None, min_length=3, max_length=500)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    diet: DietType | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(default=None, gt=0, le=100_000)

    @field_validator("diet", mode="before")
    @classmethod
    def _norm_diet(cls, v: object) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("diet must be a string")
        return normalize_diet(v)

    @field_validator("city", mode="before")
    @classmethod
    def _norm_city(cls, v: object) -> str | None:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("city must be a string")
        return normalize_city(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def _norm_allergens(cls, v: object) -> list[str] | None:
        if v is None:
            return None
        if not isinstance(v, list):
            raise ValueError("allergens must be a list of strings")
        return normalize_allergens([str(x) for x in v])

    @model_validator(mode="after")
    def _coords_pair(self) -> UpdateProfileRequest:
        if (self.lat is None) ^ (self.lng is None):
            raise ValueError("Both lat and lng must be provided together")
        return self
