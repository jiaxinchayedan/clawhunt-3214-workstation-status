"""房态变更历史落库。"""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from space.models.workstation import RoomStateHistory


def record_room_state_history(
    session: Session,
    *,
    workstation_id: uuid.UUID,
    org_id: str,
    site_id: str,
    from_status: str | None,
    to_status: str,
    changed_by: str,
    reason: str | None,
) -> RoomStateHistory:
    row = RoomStateHistory(
        org_id=org_id,
        site_id=site_id,
        workstation_id=workstation_id,
        from_status=from_status,
        to_status=to_status,
        changed_by=changed_by,
        reason=reason,
        created_by=changed_by,
    )
    session.add(row)
    session.flush()
    return row


def list_history(session: Session, workstation_id: uuid.UUID) -> list[RoomStateHistory]:
    stmt = (
        select(RoomStateHistory)
        .where(RoomStateHistory.workstation_id == workstation_id, RoomStateHistory.deleted_at.is_(None))
        .order_by(RoomStateHistory.changed_at, RoomStateHistory.id)
    )
    return list(session.scalars(stmt))
