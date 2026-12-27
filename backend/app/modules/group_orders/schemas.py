from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.modules.auth_and_profile.constants import DietType, normalize_allergens, normalize_diet
from app.modules.cart_and_order_core.schemas import CartMutationMode

GroupStatus = Literal["OPEN", "LOCKED", "CHECKED_OUT", "CANCELLED"]


class CreateGroupRequest(BaseModel):
    restaurant_id: str | None = None
    ttl_minutes: int = Field(default=120, ge=5, le=720)


class CreateGroupResponse(BaseModel):
    group_id: str
    share_code: str
    share_url: str
    status: GroupStatus
    expires_at: str


class JoinGroupRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    diet: DietType = "nonveg"
    allergens: list[str] = Field(default_factory=list)

    @field_validator("diet", mode="before")
    @classmethod
    def _norm_diet(cls, v: object) -> str:
        if not isinstance(v, str):
            raise ValueError("diet must be a string")
        return normalize_diet(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def _norm_allergens(cls, v: object) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("allergens must be a list of strings")
        return normalize_allergens([str(x) for x in v])


class JoinGroupResponse(BaseModel):
    participant_id: str
    participant_token: str
    display_name: str
    diet: DietType
    allergens: list[str]


class GroupItemRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=0, le=20)
    mode: CartMutationMode = "add"


class GroupParticipantView(BaseModel):
    id: str
    display_name: str
    diet: DietType
    is_host: bool


class GroupItemView(BaseModel):
    participant_id: str
    participant_name: str
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: int
    line_total: int


class GroupOrderView(BaseModel):
    group_id: str
    share_code: str
    city: str
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    status: GroupStatus
    expires_at: str
    participants: list[GroupParticipantView] = Field(default_factory=list)
    items: list[GroupItemView] = Field(default_factory=list)
    total_amount: int = 0
    requires_high_value_confirm: bool = False
