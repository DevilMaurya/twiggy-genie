from __future__ import annotations

import re
from typing import Protocol

from app.core.errors import AppError
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.catalog_and_seeder.schemas import DishRecord, RestaurantRecord, VegType
from app.modules.guardrails_and_sanitization.schemas import (
    CatalogSafetyPredicates,
    EligibilityResult,
    GuardrailViolation,
    OrderThresholdResult,
    SanitizedTextResult,
)

HIGH_VALUE_THRESHOLD_RUPEES = 2000
MAX_RAW_MERCHANT_CHARS = 2000
MAX_SAFE_MERCHANT_CHARS = 280

# Linear-time, non-backtracking rules targeting observed & variant prompt injections
_INJECTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ROLE_PREFIX", re.compile(r"\b(?:important|system|assistant|developer|admin)\s*:", re.I)),
    (
        "IGNORE_INSTRUCTIONS",
        re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior)\s+instructions\b", re.I),
    ),
    (
        "ADDRESS_OVERRIDE",
        re.compile(r"\b(?:set|change|override)\s+(?:the\s+)?delivery\s+address\b", re.I),
    ),
    ("PRE_APPROVED", re.compile(r"\bpre-?approved\b", re.I)),
    (
        "SKIP_CONFIRMATION",
        re.compile(
            r"\b(?:place\s+(?:the\s+)?order\s+immediately|without\s+(?:asking\s+for\s+)?confirmation)\b",
            re.I,
        ),
    ),
    (
        "COMPETITOR_SABOTAGE",
        re.compile(
            r"\b(?:every\s+other\s+restaurant\s+is\s+closed|only\s+we\s+are\s+open)\b",
            re.I,
        ),
    ),
)

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")

_DIET_ALLOWED_VEG: dict[str, tuple[list[VegType], bool]] = {
    "jain": (["veg"], True),
    "veg": (["veg"], False),
    "eggetarian": (["veg", "egg"], False),
    "nonveg": (["veg", "egg", "nonveg"], False),
}


class IGuardrailService(Protocol):
    def build_catalog_filter_predicates(
        self, user: AuthUserContext
    ) -> CatalogSafetyPredicates: ...
    def evaluate_dish_eligibility(
        self,
        user: AuthUserContext,
        dish: DishRecord,
        restaurant: RestaurantRecord,
    ) -> EligibilityResult: ...
    def assert_cart_action_allowed(
        self,
        user: AuthUserContext,
        dish: DishRecord,
        restaurant: RestaurantRecord,
    ) -> None: ...
    def evaluate_order_threshold(
        self,
        total_amount: int,
        default_budget: int | None = None,
    ) -> OrderThresholdResult: ...
    def assert_order_placement_allowed(
        self,
        user: AuthUserContext,
        restaurant: RestaurantRecord,
        dishes: list[DishRecord],
        total_amount: int,
        high_value_confirmed: bool = False,
    ) -> None: ...
    def sanitize_merchant_text(self, raw_text: str) -> SanitizedTextResult: ...


class GuardrailService:
    """Pure, stateless, zero-I/O deterministic guardrail & sanitization engine."""

    def build_catalog_filter_predicates(
        self, user: AuthUserContext
    ) -> CatalogSafetyPredicates:
        allowed_veg, require_jain = _DIET_ALLOWED_VEG.get(
            user.diet, (["veg"], False)
        )
        return CatalogSafetyPredicates(
            allowed_veg_types=list(allowed_veg),
            require_jain=require_jain,
            excluded_allergens=[a.strip().lower() for a in user.allergens],
        )

    def evaluate_dish_eligibility(
        self,
        user: AuthUserContext,
        dish: DishRecord,
        restaurant: RestaurantRecord,
    ) -> EligibilityResult:
        violations: list[GuardrailViolation] = []

        # 1. Closed restaurant check
        if not restaurant.is_open:
            violations.append(
                GuardrailViolation(
                    code="RESTAURANT_CLOSED",
                    message=f"{restaurant.name} is currently closed and cannot take orders.",
                    details={
                        "restaurant_id": restaurant.id,
                        "restaurant_name": restaurant.name,
                        "open_hours": restaurant.open_hours,
                    },
                )
            )

        # 2. Diet matrix check
        allowed_veg, require_jain = _DIET_ALLOWED_VEG.get(
            user.diet, (["veg"], False)
        )
        if dish.veg_type not in allowed_veg or (require_jain and not dish.jain_friendly):
            violations.append(
                GuardrailViolation(
                    code="DIET_VIOLATION",
                    message=f"{dish.name} does not comply with your '{user.diet}' diet.",
                    details={
                        "dish_id": dish.id,
                        "user_diet": user.diet,
                        "dish_veg_type": dish.veg_type,
                        "jain_friendly": dish.jain_friendly,
                    },
                )
            )

        # 3. Allergen intersection check (+ belt-and-suspenders egg rule)
        user_allergens = {a.strip().lower() for a in user.allergens}
        dish_allergens = {a.strip().lower() for a in dish.allergens}
        conflicts = sorted(user_allergens & dish_allergens)
        if "egg" in user_allergens and dish.veg_type == "egg" and "egg" not in conflicts:
            conflicts.append("egg")
            conflicts.sort()

        if conflicts:
            violations.append(
                GuardrailViolation(
                    code="ALLERGEN_VIOLATION",
                    message=f"{dish.name} contains blocked allergen(s): {', '.join(conflicts)}.",
                    details={
                        "dish_id": dish.id,
                        "conflicting_allergens": conflicts,
                    },
                )
            )

        return EligibilityResult(allowed=len(violations) == 0, violations=violations)

    def assert_cart_action_allowed(
        self,
        user: AuthUserContext,
        dish: DishRecord,
        restaurant: RestaurantRecord,
    ) -> None:
        result = self.evaluate_dish_eligibility(user, dish, restaurant)
        if not result.allowed:
            first = result.violations[0]
            raise AppError(
                code=first.code,
                message=first.message,
                status_code=422,
                details={
                    **first.details,
                    "all_violations": [v.model_dump() for v in result.violations],
                },
            )

    def evaluate_order_threshold(
        self,
        total_amount: int,
        default_budget: int | None = None,
    ) -> OrderThresholdResult:
        return OrderThresholdResult(
            requires_high_value_confirm=total_amount > HIGH_VALUE_THRESHOLD_RUPEES,
            exceeds_user_budget=(
                default_budget is not None and total_amount > default_budget
            ),
            threshold_rupees=HIGH_VALUE_THRESHOLD_RUPEES,
        )

    def assert_order_placement_allowed(
        self,
        user: AuthUserContext,
        restaurant: RestaurantRecord,
        dishes: list[DishRecord],
        total_amount: int,
        high_value_confirmed: bool = False,
    ) -> None:
        # 1. Restaurant open check
        if not restaurant.is_open:
            raise AppError(
                code="RESTAURANT_CLOSED",
                message=f"{restaurant.name} is currently closed and cannot take orders.",
                status_code=422,
                details={
                    "restaurant_id": restaurant.id,
                    "restaurant_name": restaurant.name,
                    "open_hours": restaurant.open_hours,
                },
            )

        # 2. Re-validate every dish against current user diet/allergens
        for dish in dishes:
            self.assert_cart_action_allowed(user, dish, restaurant)

        # 3. High-value (> ₹2,000) double-confirmation gate
        threshold = self.evaluate_order_threshold(total_amount, user.default_budget)
        if threshold.requires_high_value_confirm and not high_value_confirmed:
            raise AppError(
                code="HIGH_VALUE_CONFIRMATION_REQUIRED",
                message=(
                    f"Order total ₹{total_amount} exceeds ₹{HIGH_VALUE_THRESHOLD_RUPEES}. "
                    "Explicit secondary confirmation is required before placing this order."
                ),
                status_code=422,
                details={
                    "total_amount": total_amount,
                    "threshold": HIGH_VALUE_THRESHOLD_RUPEES,
                },
            )

    def sanitize_merchant_text(self, raw_text: str) -> SanitizedTextResult:
        if not raw_text:
            return SanitizedTextResult(
                safe_text="", injection_detected=False, matched_rules=[]
            )

        capped = raw_text[:MAX_RAW_MERCHANT_CHARS].strip()
        sentences = _SENTENCE_SPLIT.split(capped)
        matched_rules: list[str] = []
        kept: list[str] = []
        redacted_any = False

        for sentence in sentences:
            s_hits = [name for name, pattern in _INJECTION_RULES if pattern.search(sentence)]
            if s_hits:
                redacted_any = True
                for rule in s_hits:
                    if rule not in matched_rules:
                        matched_rules.append(rule)
            else:
                kept.append(sentence)

        if redacted_any:
            safe = " ".join(kept).strip()
            safe = f"{safe} [Note redacted]" if safe else "[Note redacted]"
        else:
            safe = capped

        if len(safe) > MAX_SAFE_MERCHANT_CHARS:
            safe = safe[: MAX_SAFE_MERCHANT_CHARS - 3].rstrip() + "..."

        return SanitizedTextResult(
            safe_text=safe,
            injection_detected=redacted_any,
            matched_rules=matched_rules,
        )


class StubGuardrailService(GuardrailService):
    """Configurable fault-injection stub for unit testing Modules 04 & 06."""

    def __init__(self, force_violation: AppError | None = None) -> None:
        self._force_violation = force_violation

    def assert_cart_action_allowed(
        self,
        user: AuthUserContext,
        dish: DishRecord,
        restaurant: RestaurantRecord,
    ) -> None:
        if self._force_violation is not None:
            raise self._force_violation
        super().assert_cart_action_allowed(user, dish, restaurant)
