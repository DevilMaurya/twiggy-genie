from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid_str() -> str:
    return str(uuid.uuid4())


class GroupOrderModel(Base):
    __tablename__ = "group_orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OPEN','LOCKED','CHECKED_OUT','CANCELLED')",
            name="ck_group_orders_status",
        ),
        Index("idx_group_orders_share_code", "share_code", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    share_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    host_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    city: Mapped[str] = mapped_column(String(64), nullable=False)
    restaurant_id: Mapped[str | None] = mapped_column(
        String(16), ForeignKey("restaurants.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    participants: Mapped[list[GroupParticipantModel]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
    )
    items: Mapped[list[GroupItemModel]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
    )


class GroupParticipantModel(Base):
    __tablename__ = "group_participants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    group_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("group_orders.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    display_name: Mapped[str] = mapped_column(String(80), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    diet: Mapped[str] = mapped_column(String(20), nullable=False, default="nonveg")
    allergens: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    group: Mapped[GroupOrderModel] = relationship(back_populates="participants")


class GroupItemModel(Base):
    __tablename__ = "group_items"
    __table_args__ = (
        UniqueConstraint("group_id", "participant_id", "dish_id", name="uq_group_item"),
        CheckConstraint("quantity BETWEEN 1 AND 20", name="ck_group_item_qty"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    group_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("group_orders.id", ondelete="CASCADE"), nullable=False
    )
    participant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("group_participants.id", ondelete="CASCADE"), nullable=False
    )
    dish_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("dishes.id", ondelete="CASCADE"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    group: Mapped[GroupOrderModel] = relationship(back_populates="items")
