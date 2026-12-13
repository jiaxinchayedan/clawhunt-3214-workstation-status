"""验收 3：批量生成接口重复调用是幂等的。"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from space.models import RoomStateHistory, Workstation
from space.services.unit_capacity import FixtureUnitCapacityProvider, get_unit_capacity_provider
from tests.conftest import HEADERS, ORG_ID, SITE_ID, UNIT_COUNT, UNIT_ID, USER_ID, tenant_aware_provider

URL = f"/api/space/units/{UNIT_ID}/workstations/generate"
OTHER_HEADERS = {
    "X-User-Id": "user-demo-0002",
    "X-Org-Id": "org-demo-0002",
    "X-Site-Id": "site-demo-0002",
}


def _total(session) -> int:
    return session.scalar(select(func.count()).select_from(Workstation))


def _history_total(session) -> int:
    return session.scalar(select(func.count()).select_from(RoomStateHistory))


def test_generate_is_idempotent(client, db_session):
    first = client.post(URL, headers=HEADERS)
    assert first.status_code == 200
    assert first.json()["created"] == UNIT_COUNT
    assert first.json()["skipped"] == 0
    total_after_first = _total(db_session)
    assert total_after_first == UNIT_COUNT

    for _ in range(2):
        resp = client.post(URL, headers=HEADERS)
        assert resp.status_code == 200
        assert resp.json()["created"] == 0
        assert resp.json()["skipped"] == UNIT_COUNT
        db_session.expire_all()
        assert _total(db_session) == total_after_first


def test_generate_codes_start_at_ws_001(client, db_session):
    resp = client.post(URL, headers=HEADERS)
    assert resp.status_code == 200

    codes = db_session.scalars(
        select(Workstation.code).where(Workstation.unit_id == UNIT_ID).order_by(Workstation.code)
    ).all()
    assert codes[0] == "WS-001"
    assert codes[-1] == f"WS-{UNIT_COUNT:03d}"
    assert len(codes) == UNIT_COUNT


def test_unique_index_on_unit_and_code(client, db_session):
    client.post(URL, headers=HEADERS)
    db_session.add(
        Workstation(
            id=uuid.uuid4(),
            org_id=ORG_ID,
            site_id=SITE_ID,
            unit_id=UNIT_ID,
            code="WS-001",
            status="available",
            created_by=USER_ID,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_generate_cross_tenant_unit_returns_404(client, db_session):
    """跨租户用同一个 unit_id 调用生成：404，且不产生任何工位与历史记录。

    唯一索引只建在 (unit_id, code) 上、不含租户列，若不校验归属，
    另一个租户会静默拿到 created=0 / skipped=12 的 200 响应。
    """
    first = client.post(URL, headers=HEADERS)
    assert first.status_code == 200
    assert first.json()["created"] == UNIT_COUNT

    resp = client.post(URL, headers=OTHER_HEADERS)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "UNIT_NOT_FOUND"

    db_session.expire_all()
    assert _total(db_session) == UNIT_COUNT
    assert (
        db_session.scalar(
            select(func.count()).select_from(Workstation).where(Workstation.org_id == OTHER_HEADERS["X-Org-Id"])
        )
        == 0
    )
    assert _history_total(db_session) == 0


def test_generate_unit_owned_by_other_tenant_via_provider_returns_404(client, db_session):
    """单元提供方声明了归属且与请求方不一致时，库中还没有任何工位也应 404。"""
    from space.main import app

    class _OwnedProvider(FixtureUnitCapacityProvider):
        def get_unit_tenant(self, unit_id):
            return (ORG_ID, SITE_ID) if unit_id == UNIT_ID else None

    app.dependency_overrides[get_unit_capacity_provider] = lambda: _OwnedProvider({UNIT_ID: UNIT_COUNT})
    try:
        resp = client.post(URL, headers=OTHER_HEADERS)
    finally:
        app.dependency_overrides[get_unit_capacity_provider] = tenant_aware_provider

    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "UNIT_NOT_FOUND"
    db_session.expire_all()
    assert _total(db_session) == 0
    assert _history_total(db_session) == 0


def test_generate_without_tenant_source_returns_404_and_writes_nothing(client, db_session):
    """既无 get_unit_tenant、库中也无该单元工位时：合法租户首调也 404，且不写入。"""
    from space.main import app

    app.dependency_overrides[get_unit_capacity_provider] = lambda: FixtureUnitCapacityProvider(
        {UNIT_ID: UNIT_COUNT}
    )
    try:
        resp = client.post(URL, headers=HEADERS)
    finally:
        app.dependency_overrides[get_unit_capacity_provider] = tenant_aware_provider

    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "UNIT_NOT_FOUND"
    db_session.expire_all()
    assert _total(db_session) == 0
    assert _history_total(db_session) == 0


def test_generate_other_tenant_first_call_returns_404(client, db_session):
    """空库下外租户首调：404，不占坑、不写任何行（否则会永久锁死合法租户）。"""
    from space.main import app

    app.dependency_overrides[get_unit_capacity_provider] = lambda: FixtureUnitCapacityProvider(
        {UNIT_ID: UNIT_COUNT}
    )
    try:
        resp = client.post(URL, headers=OTHER_HEADERS)
    finally:
        app.dependency_overrides[get_unit_capacity_provider] = tenant_aware_provider

    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "UNIT_NOT_FOUND"
    db_session.expire_all()
    assert _total(db_session) == 0
    assert _history_total(db_session) == 0


def test_generate_db_derived_tenant_blocks_other_tenant(client, db_session):
    """提供方未声明归属时，以库中已有工位的 (org_id, site_id) 为准。"""
    from space.main import app

    first = client.post(URL, headers=HEADERS)
    assert first.status_code == 200
    assert first.json()["created"] == UNIT_COUNT

    app.dependency_overrides[get_unit_capacity_provider] = lambda: FixtureUnitCapacityProvider(
        {UNIT_ID: UNIT_COUNT}
    )
    try:
        resp = client.post(URL, headers=OTHER_HEADERS)
    finally:
        app.dependency_overrides[get_unit_capacity_provider] = tenant_aware_provider

    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "UNIT_NOT_FOUND"
    db_session.expire_all()
    assert _total(db_session) == UNIT_COUNT
    assert _history_total(db_session) == 0


def test_generate_negative_count_returns_400(client, db_session):
    """单元工位数为负：400 INVALID_WORKSTATION_COUNT，不写入任何行。"""
    from space.main import app

    app.dependency_overrides[get_unit_capacity_provider] = lambda: _NegativeProvider()
    try:
        resp = client.post(URL, headers=HEADERS)
    finally:
        app.dependency_overrides[get_unit_capacity_provider] = tenant_aware_provider

    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "INVALID_WORKSTATION_COUNT"
    db_session.expire_all()
    assert _total(db_session) == 0


def test_generate_zero_count_returns_200(client, db_session):
    """单元工位数为 0：200 created=0。"""
    from space.main import app

    app.dependency_overrides[get_unit_capacity_provider] = lambda: _ZeroProvider()
    try:
        resp = client.post(URL, headers=HEADERS)
    finally:
        app.dependency_overrides[get_unit_capacity_provider] = tenant_aware_provider

    assert resp.status_code == 200
    assert resp.json()["created"] == 0
    assert resp.json()["skipped"] == 0
    db_session.expire_all()
    assert _total(db_session) == 0


def test_generate_unknown_unit_returns_404(client):
    resp = client.post("/api/space/units/unit-demo-999/workstations/generate", headers=HEADERS)
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "UNIT_NOT_FOUND"


class _NegativeProvider(FixtureUnitCapacityProvider):
    def __init__(self) -> None:
        super().__init__({UNIT_ID: -1})

    def get_unit_tenant(self, unit_id):
        return (ORG_ID, SITE_ID) if unit_id == UNIT_ID else None


class _ZeroProvider(FixtureUnitCapacityProvider):
    def __init__(self) -> None:
        super().__init__({UNIT_ID: 0})

    def get_unit_tenant(self, unit_id):
        return (ORG_ID, SITE_ID) if unit_id == UNIT_ID else None
