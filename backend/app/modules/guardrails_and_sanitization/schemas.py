from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.modules.catalog_and_seeder.schemas import VegType

GuardrailViolationCode = Literal[
    "RESTAURANT_CLOSED",
    "DIET_VIOLATION",
    "ALLERGEN_VIOLATION",
    "HIGH_VALUE_CONFIRMATION_REQUIRED",
]


class CatalogSafetyPredicates(BaseModel):
    allowed_veg_types: list[VegType]
    require_jain: bool
    excluded_allergens: list[str]


class GuardrailViolation(BaseModel):
    code: GuardrailViolationCode
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class EligibilityResult(BaseModel):
    allowed: bool
    violations: list[GuardrailViolation] = Field(default_factory=list)


class OrderThresholdResult(BaseModel):
    requires_high_value_confirm: bool
    exceeds_user_budget: bool
    threshold_rupees: int = 2000


class SanitizedTextResult(BaseModel):
    safe_text: str
    injection_detected: bool
    matched_rules: list[str] = Field(default_factory=list)
