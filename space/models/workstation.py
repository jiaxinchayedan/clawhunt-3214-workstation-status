"""workstation 与 room_state_history 两张业务表。

统一字段：id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at（软删除）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Index, String, Text, Uuid, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[str] = mapped_column(String(64), nullable=False)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Workstation(TimestampMixin, Base):
    """工位。status 取值：available / occupied / maintenance / disabled。

    occupied 只能由租约流程写入；本单的手工接口不接受 occupied 作为目标值。
    """

    __tablename__ = "workstation"
    __table_args__ = (
        Index("uq_workstation_unit_code", "unit_id", "code", unique=True),
        Index("ix_workstation_org_site", "org_id", "site_id"),
    )

    unit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="available")


class RoomStateHistory(TimestampMixin, Base):
    """房态变更历史：工位每次状态变化写一行。"""

    __tablename__ = "room_state_history"
    __table_args__ = (
        Index("ix_room_state_history_workstation", "workstation_id", "changed_at"),
        Index("ix_room_state_history_org_site", "org_id", "site_id"),
    )

    workstation_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_by: Mapped[str] = mapped_column(String(64), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
