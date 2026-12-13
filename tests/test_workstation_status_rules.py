"""验收 1：已租工位手工改为空置返回 409。

「已租」判定：工位 status 为 occupied，或存在有效租约
（lease.status='active' 且 deleted_at 为空，且 org_id / site_id 与当前工位一致）。
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql

from space.models import RoomStateHistory, Workstation
from space.services.workstation_status import select_workstation_for_update
from tests.conftest import HEADERS, ORG_ID, SITE_ID, seed_lease, seed_workstation


def _history_count(session) -> int:
    return session.scalar(select(func.count()).select_from(RoomStateHistory))


def test_occupied_to_available_rejected(client, db_session, audit_stub):
    """验收 1 断言（保持不变）：409 + code + 状态未变 + 历史 0 行 + 审计 0 次。"""
    ws = seed_workstation(db_session, status="occupied")
    seed_lease(db_session, ws.id, status="active")
    before = db_session.get(Workstation, ws.id).status

    resp = client.patch(
        f"/api/space/workstations/{ws.id}",
        json={"status": "available", "reason": "手工置空"},
        headers=HEADERS,
    )

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "WORKSTATION_OCCUPIED"
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == before
    # 被拒绝的请求不写历史、不调审计
    assert db_session.scalar(select(func.count()).select_from(RoomStateHistory)) == 0
    assert audit_stub.call_count == 0


def test_occupied_without_lease_to_available_rejected(client, db_session, audit_stub):
    """status='occupied' 但没有 lease 行：仍必须 409（不依赖租约表）。"""
    ws = seed_workstation(db_session, status="occupied")

    resp = client.patch(
        f"/api/space/workstations/{ws.id}",
        json={"status": "available", "reason": "手工置空"},
        headers=HEADERS,
    )

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "WORKSTATION_OCCUPIED"
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == "occupied"
    assert _history_count(db_session) == 0
    assert audit_stub.call_count == 0


def test_active_lease_on_available_workstation_to_available_rejected(client, db_session, audit_stub):
    """工位状态不是 occupied 但存在有效租约：改空置同样 409。"""
    ws = seed_workstation(db_session, status="available")
    seed_lease(db_session, ws.id, status="active")

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "available"}, headers=HEADERS)

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "WORKSTATION_OCCUPIED"
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == "available"
    assert _history_count(db_session) == 0
    assert audit_stub.call_count == 0


def test_active_lease_of_other_tenant_does_not_block(client, db_session, audit_stub):
    """其他租户名下的 active 租约（脏数据）不阻塞本租户。"""
    ws = seed_workstation(db_session, status="available")
    other = seed_lease(db_session, ws.id, status="active")
    other.org_id = "org-demo-0002"
    other.site_id = "site-demo-0002"
    db_session.commit()

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "available"}, headers=HEADERS)

    assert resp.status_code == 200
    assert resp.json()["status"] == "available"
    assert _history_count(db_session) == 1


def test_lease_table_missing_occupied_to_available_rejected(client, db_session, audit_stub, drop_lease_table):
    """lease 表不存在时：按无租约处理，仍按 status='occupied' 判定，返回 409 而不是 500。"""
    ws = seed_workstation(db_session, status="occupied")

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "available"}, headers=HEADERS)

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "WORKSTATION_OCCUPIED"
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == "occupied"
    assert _history_count(db_session) == 0
    assert audit_stub.call_count == 0


def test_lease_table_missing_available_to_maintenance_allowed(client, db_session, audit_stub, drop_lease_table):
    """lease 表不存在且工位不是 occupied：正常放行，写 1 行历史。"""
    ws = seed_workstation(db_session, status="available")

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "maintenance"}, headers=HEADERS)

    assert resp.status_code == 200
    assert resp.json()["status"] == "maintenance"
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == "maintenance"
    assert _history_count(db_session) == 1
    assert audit_stub.call_count == 1


def test_occupied_to_maintenance_allowed(client, db_session, audit_stub):
    """已租工位改维修：按订单原文放行（只拦改为空置）。"""
    ws = seed_workstation(db_session, status="occupied")
    seed_lease(db_session, ws.id, status="active")

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "maintenance"}, headers=HEADERS)

    assert resp.status_code == 200
    assert resp.json()["status"] == "maintenance"
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == "maintenance"

    rows = db_session.scalars(select(RoomStateHistory)).all()
    assert len(rows) == 1
    assert rows[0].from_status == "occupied"
    assert rows[0].to_status == "maintenance"
    assert rows[0].changed_by == HEADERS["X-User-Id"]
    assert audit_stub.call_count == 1


def test_occupied_to_disabled_allowed(client, db_session, audit_stub):
    """已租工位改停用：按订单原文放行（只拦改为空置）。"""
    ws = seed_workstation(db_session, status="occupied")
    seed_lease(db_session, ws.id, status="active")

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "disabled"}, headers=HEADERS)

    assert resp.status_code == 200
    assert resp.json()["status"] == "disabled"
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == "disabled"

    rows = db_session.scalars(select(RoomStateHistory)).all()
    assert len(rows) == 1
    assert rows[0].from_status == "occupied"
    assert rows[0].to_status == "disabled"
    assert rows[0].changed_by == HEADERS["X-User-Id"]
    assert audit_stub.call_count == 1


def test_terminated_lease_allows_available(client, db_session):
    """租约已终止且工位状态不是 occupied：允许改空置。"""
    ws = seed_workstation(db_session, status="maintenance")
    seed_lease(db_session, ws.id, status="terminated")

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "available"}, headers=HEADERS)

    assert resp.status_code == 200
    assert resp.json()["status"] == "available"


def test_soft_deleted_lease_allows_available(client, db_session):
    """租约已软删除且工位状态不是 occupied：允许改空置。"""
    ws = seed_workstation(db_session, status="maintenance")
    seed_lease(db_session, ws.id, status="active", deleted=True)

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "available"}, headers=HEADERS)

    assert resp.status_code == 200
    assert resp.json()["status"] == "available"


def test_occupied_status_with_terminated_lease_still_rejected(client, db_session):
    """status='occupied' 即视为已租：即使租约行已终止，手工改空置仍 409。

    空置只能由租约终止流程释放（该流程同时把 status 改回 available）。
    """
    ws = seed_workstation(db_session, status="occupied")
    seed_lease(db_session, ws.id, status="terminated")

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "available"}, headers=HEADERS)

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "WORKSTATION_OCCUPIED"
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == "occupied"


def test_manual_status_change_allowed_without_lease(client, db_session):
    ws = seed_workstation(db_session, status="available")

    for target in ("maintenance", "disabled", "available"):
        resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": target}, headers=HEADERS)
        assert resp.status_code == 200
        assert resp.json()["status"] == target


def test_target_status_occupied_rejected(client, db_session):
    ws = seed_workstation(db_session, status="available")

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "occupied"}, headers=HEADERS)

    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "INVALID_TARGET_STATUS"


def test_unknown_workstation_returns_404(client):
    resp = client.patch(
        "/api/space/workstations/00000000-0000-0000-0000-000000000000",
        json={"status": "maintenance"},
        headers=HEADERS,
    )
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "WORKSTATION_NOT_FOUND"


def test_status_select_uses_row_lock_on_postgresql():
    """读取工位必须带行锁（PostgreSQL 上渲染 FOR UPDATE），用于收敛并发竞态。"""
    stmt = select_workstation_for_update(
        workstation_id="00000000-0000-0000-0000-000000000000", org_id=ORG_ID, site_id=SITE_ID
    )
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in sql
