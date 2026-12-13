"""工位状态变更服务。

规则：
- 手工目标状态只允许 maintenance / disabled / available；
- 「已租」判定：工位当前 status 为 occupied，**或** 存在有效租约
  （lease.status='active' 且 deleted_at 为空，且 org_id / site_id 与当前工位一致）；
- 目标状态是 available（空置）且工位「已租」时拒绝，返回 409 WORKSTATION_OCCUPIED，
  空置只能由租约终止流程释放；被拒绝的请求不改库、不写历史、不调审计；
- 目标状态是 maintenance / disabled 时不拦，按订单原文「已租工位不能手工改为空置」执行；
- lease 表不存在或查询失败时按「无有效租约行」处理（不 500），此时仍按
  workstation.status == 'occupied' 判定；
- 读取工位时加行锁（with_for_update），状态写入、房态历史插入、审计调用在同一事务内，
  任一步失败整体回滚。
"""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from space.models.lease import Lease
from space.models.workstation import Workstation, utcnow
from space.services.audit import AuditClient
from space.services.room_state_history import record_room_state_history

MANUAL_TARGET_STATUSES = ("maintenance", "disabled", "available")
AUDIT_EVENT = "workstation.status_changed"
OCCUPIED_STATUS = "occupied"


def select_workstation_for_update(
    *,
    workstation_id: uuid.UUID,
    org_id: str,
    site_id: str,
):
    """按租户条件查工位并加行锁。

    with_for_update() 在 PostgreSQL 上渲染 SELECT ... FOR UPDATE，
    把并发的状态修改与租约查询串行化，避免「查完租约再写状态」之间的竞态；
    SQLite 等不支持行锁的方言会自动忽略该子句。
    """
    return (
        select(Workstation)
        .where(
            Workstation.id == workstation_id,
            Workstation.org_id == org_id,
            Workstation.site_id == site_id,
            Workstation.deleted_at.is_(None),
        )
        .with_for_update()
    )


def has_active_lease(
    session: Session,
    *,
    workstation_id: uuid.UUID,
    org_id: str,
    site_id: str,
) -> bool:
    """是否存在有效租约（只读引用租约表）。

    带 org_id / site_id 过滤：其他租户名下的 active 租约（脏数据）不算本工位的有效租约。
    lease 表不存在或查询失败时返回 False（按「无有效租约行」处理），不向外抛错；
    查询放在 SAVEPOINT 里，失败后当前事务仍可继续使用。
    """
    stmt = select(Lease.id).where(
        Lease.workstation_id == workstation_id,
        Lease.org_id == org_id,
        Lease.site_id == site_id,
        Lease.status == "active",
        Lease.deleted_at.is_(None),
    )
    try:
        with session.begin_nested():
            return session.execute(stmt).first() is not None
    except SQLAlchemyError:
        return False


def is_occupied(session: Session, *, workstation: Workstation, org_id: str, site_id: str) -> bool:
    """工位是否「已租」：状态为 occupied 或存在有效租约。"""
    if workstation.status == OCCUPIED_STATUS:
        return True
    return has_active_lease(
        session, workstation_id=workstation.id, org_id=org_id, site_id=site_id
    )


def change_workstation_status(
    session: Session,
    *,
    workstation_id: uuid.UUID,
    to_status: str,
    reason: str | None,
    org_id: str,
    site_id: str,
    actor_id: str,
    audit: AuditClient,
) -> Workstation:
    if to_status not in MANUAL_TARGET_STATUSES:
        raise HTTPException(status_code=422, detail={"code": "INVALID_TARGET_STATUS"})

    try:
        workstation = session.execute(
            select_workstation_for_update(
                workstation_id=workstation_id, org_id=org_id, site_id=site_id
            )
        ).scalar_one_or_none()
        if workstation is None:
            raise HTTPException(status_code=404, detail={"code": "WORKSTATION_NOT_FOUND"})

        if to_status == "available" and is_occupied(
            session, workstation=workstation, org_id=org_id, site_id=site_id
        ):
            raise HTTPException(
                status_code=409,
                detail={"code": "WORKSTATION_OCCUPIED"},
            )

        from_status = workstation.status
        workstation.status = to_status
        workstation.updated_at = utcnow()

        record_room_state_history(
            session,
            workstation_id=workstation.id,
            org_id=org_id,
            site_id=site_id,
            from_status=from_status,
            to_status=to_status,
            changed_by=actor_id,
            reason=reason,
        )

        audit.record_audit(
            event=AUDIT_EVENT,
            org_id=org_id,
            site_id=site_id,
            actor_id=actor_id,
            resource_type="workstation",
            resource_id=str(workstation.id),
            payload={"from_status": from_status, "to_status": to_status, "reason": reason},
            session=session,
        )

        session.commit()
    except Exception:
        session.rollback()
        raise
    return workstation


__all__ = [
    "MANUAL_TARGET_STATUSES",
    "AUDIT_EVENT",
    "change_workstation_status",
    "has_active_lease",
    "is_occupied",
    "select_workstation_for_update",
]
