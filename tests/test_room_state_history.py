"""验收 2：每次状态变化都在房态历史中留下记录，且与状态写入同事务。"""
from __future__ import annotations

from sqlalchemy import func, select

from space.models import RoomStateHistory, Workstation
from tests.conftest import HEADERS, seed_workstation


def _history_count(session) -> int:
    return session.scalar(select(func.count()).select_from(RoomStateHistory))


def test_room_state_history(client, db_session, audit_stub):
    ws = seed_workstation(db_session, status="available")
    before_count = _history_count(db_session)
    before_audit = audit_stub.call_count

    resp = client.patch(
        f"/api/space/workstations/{ws.id}",
        json={"status": "maintenance", "reason": "灯带更换"},
        headers=HEADERS,
    )

    assert resp.status_code == 200
    db_session.expire_all()
    assert _history_count(db_session) == before_count + 1

    row = db_session.scalars(select(RoomStateHistory)).one()
    assert row.workstation_id == ws.id
    assert row.from_status == "available"
    assert row.to_status == "maintenance"
    assert row.changed_by == HEADERS["X-User-Id"]
    assert row.reason == "灯带更换"
    assert row.changed_at is not None

    assert audit_stub.call_count == before_audit + 1
    call = audit_stub.calls[-1]
    assert call["event"] == "workstation.status_changed"
    assert call["actor_id"] == HEADERS["X-User-Id"]
    assert call["resource_id"] == str(ws.id)
    assert call["payload"]["to_status"] == "maintenance"


def test_every_change_appends_one_row(client, db_session):
    ws = seed_workstation(db_session, status="available")

    for target in ("maintenance", "disabled", "available"):
        resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": target}, headers=HEADERS)
        assert resp.status_code == 200

    db_session.expire_all()
    rows = db_session.scalars(select(RoomStateHistory).order_by(RoomStateHistory.changed_at)).all()
    assert [r.to_status for r in rows] == ["maintenance", "disabled", "available"]


def test_rollback_keeps_status_and_history_uncommitted(client, db_session, audit_stub, monkeypatch):
    """审计调用抛错时，状态写入与历史插入一起回滚。"""
    ws = seed_workstation(db_session, status="available")

    def boom(**kwargs):
        raise RuntimeError("audit backend down")

    monkeypatch.setattr(audit_stub, "record_audit", boom)

    resp = client.patch(f"/api/space/workstations/{ws.id}", json={"status": "disabled"}, headers=HEADERS)

    assert resp.status_code == 500
    db_session.expire_all()
    assert db_session.get(Workstation, ws.id).status == "available"
    assert _history_count(db_session) == 0
