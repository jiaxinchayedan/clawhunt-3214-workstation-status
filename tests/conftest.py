"""测试夹具：全部使用虚构数据。

测试库由环境变量 DATABASE_URL 指定，缺省 SQLite 内存库；
远程验证时把 DATABASE_URL 指向 PostgreSQL 16。
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from space.api.workstations import router  # noqa: F401  (确保路由已注册)
from space.db import build_engine, get_session
from space.main import app
from space.models import Base, Lease, RoomStateHistory, Workstation
from space.services.audit import AuditStub, get_audit_client
from space.services.unit_capacity import FixtureUnitCapacityProvider, get_unit_capacity_provider

# 虚构测试数据
ORG_ID = "org-demo-0001"
SITE_ID = "site-demo-0001"
USER_ID = "user-demo-0001"
UNIT_ID = "unit-demo-001"
UNIT_COUNT = 12
HEADERS = {"X-User-Id": USER_ID, "X-Org-Id": ORG_ID, "X-Site-Id": SITE_ID}


class TenantAwareFixtureProvider(FixtureUnitCapacityProvider):
    """夹具提供方：除工位数外还声明单元归属（get_unit_tenant）。

    这是「有可靠归属来源」的一支；不实现 get_unit_tenant 的
    FixtureUnitCapacityProvider 用于验证「没有可靠归属来源必须拒绝」。
    """

    def __init__(self, fixture: dict[str, int], tenants: dict[str, tuple[str, str]]) -> None:
        super().__init__(fixture)
        self.tenants = dict(tenants)

    def get_unit_tenant(self, unit_id: str):
        return self.tenants.get(unit_id)


FIXTURE_UNITS = {UNIT_ID: UNIT_COUNT, "unit-demo-002": 3}
FIXTURE_TENANTS = {UNIT_ID: (ORG_ID, SITE_ID), "unit-demo-002": (ORG_ID, SITE_ID)}


def tenant_aware_provider() -> TenantAwareFixtureProvider:
    return TenantAwareFixtureProvider(FIXTURE_UNITS, FIXTURE_TENANTS)


@pytest.fixture()
def drop_lease_table(engine):
    """临时删除 lease 表，验证真实环境缺表时接口不 500；用例结束后重建。"""
    Lease.__table__.drop(engine)
    try:
        yield
    finally:
        Lease.__table__.create(engine)


@pytest.fixture(scope="session")
def engine():
    eng = build_engine(os.environ.get("DATABASE_URL"))
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@pytest.fixture()
def db_session(session_factory) -> Session:
    session = session_factory()
    # 每个用例前清空三张表，保证计数断言稳定
    session.execute(delete(RoomStateHistory))
    session.execute(delete(Workstation))
    session.execute(delete(Lease))
    session.commit()
    yield session
    session.close()


@pytest.fixture()
def audit_stub() -> AuditStub:
    return AuditStub()


@pytest.fixture()
def client(db_session, session_factory, audit_stub) -> TestClient:
    def _get_session():
        s = session_factory()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_session] = _get_session
    app.dependency_overrides[get_audit_client] = lambda: audit_stub
    app.dependency_overrides[get_unit_capacity_provider] = tenant_aware_provider
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


def seed_workstation(session: Session, *, status: str = "available", unit_id: str = UNIT_ID, code: str = "WS-001") -> Workstation:
    ws = Workstation(
        id=uuid.uuid4(),
        org_id=ORG_ID,
        site_id=SITE_ID,
        unit_id=unit_id,
        code=code,
        status=status,
        created_by=USER_ID,
    )
    session.add(ws)
    session.commit()
    return ws


def seed_lease(session: Session, workstation_id: uuid.UUID, *, status: str = "active", deleted: bool = False) -> Lease:
    lease = Lease(
        id=uuid.uuid4(),
        org_id=ORG_ID,
        site_id=SITE_ID,
        workstation_id=workstation_id,
        status=status,
        created_by=USER_ID,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        deleted_at=datetime.now(timezone.utc) if deleted else None,
    )
    session.add(lease)
    session.commit()
    return lease
