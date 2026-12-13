"""工位批量生成服务。

按单元工位数与编码规则（WS-001 起）分批插入，
使用 INSERT ... ON CONFLICT (unit_id, code) DO NOTHING 保证重复调用幂等，
响应返回 created 与 skipped 两个计数。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from space.models.workstation import Workstation, utcnow
from space.services.unit_capacity import UnitCapacityProvider

CODE_PREFIX = "WS-"
BATCH_SIZE = 500


def build_code(index: int) -> str:
    """编码规则：WS-001 起，序号从 1 开始，至少三位补零。"""
    return f"{CODE_PREFIX}{index:03d}"


class InvalidWorkstationCount(ValueError):
    """单元工位数为负等非法输入，路由层转 400 INVALID_WORKSTATION_COUNT。"""


@dataclass
class GenerateResult:
    unit_id: str
    requested: int
    created: int
    skipped: int


def _insert_stmt(dialect: str):
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        return pg_insert(Workstation.__table__)
    if dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert

        return sqlite_insert(Workstation.__table__)
    raise RuntimeError(f"unsupported dialect for ON CONFLICT: {dialect}")


def _unit_tenants_from_db(session: Session, unit_id: str) -> set[tuple[str, str]]:
    """该单元已存在工位（含软删除）所属的 (org_id, site_id) 集合。"""
    rows = session.execute(
        select(Workstation.org_id, Workstation.site_id).where(Workstation.unit_id == unit_id).distinct()
    ).all()
    return {(str(org), str(site)) for org, site in rows}


def ensure_unit_belongs_to_tenant(
    session: Session,
    *,
    unit_id: str,
    org_id: str,
    site_id: str,
    capacity: UnitCapacityProvider,
) -> None:
    """生成前校验单元归属，跨租户调用按「查不到」处理（404）。

    唯一索引只建在 (unit_id, code) 上、不含租户列，因此不同租户用同一个 unit_id
    调用时 INSERT ... ON CONFLICT DO NOTHING 会静默插入 0 行、接口却返回 200。
    这里在插入前显式校验归属，不一致就抛 LookupError（路由层转 404），
    不再返回 created=0 的静默成功。

    归属来源优先级：
    1. 单元工位数提供方若实现 get_unit_tenant(unit_id) 且返回非空，以其为准；
    2. 否则以库中该单元已有工位的 (org_id, site_id) 为准（含已软删除的工位）；
    3. 两者都没有可靠来源时**拒绝**（404 UNIT_NOT_FOUND），绝不写入。

    第 3 条是必须的：若在没有可靠归属来源时放行，外租户可以先用同一个 unit_id
    把工位占进库（唯一索引只含 (unit_id, code)，不含租户列），此后合法租户
    会被永久判成跨租户而 404。
    """
    getter = getattr(capacity, "get_unit_tenant", None)
    if callable(getter):
        tenant = getter(unit_id)
        if tenant is not None:
            declared = (str(tenant[0]), str(tenant[1]))
            if declared != (org_id, site_id):
                raise LookupError(f"unit not found for tenant: {unit_id}")
            return

    tenants = _unit_tenants_from_db(session, unit_id)
    if not tenants:
        # 既没有提供方声明，库里也没有任何工位可作为归属依据：拒绝，不写入
        raise LookupError(f"unit tenant unknown: {unit_id}")
    if (org_id, site_id) not in tenants:
        raise LookupError(f"unit not found for tenant: {unit_id}")


def generate_workstations(
    session: Session,
    *,
    unit_id: str,
    org_id: str,
    site_id: str,
    created_by: str,
    capacity: UnitCapacityProvider,
) -> GenerateResult:
    count = capacity.get_workstation_count(unit_id)
    if count is None:
        raise LookupError(f"unit not found: {unit_id}")
    if count < 0:
        raise InvalidWorkstationCount(f"workstation count must be >= 0, got {count}")

    ensure_unit_belongs_to_tenant(
        session, unit_id=unit_id, org_id=org_id, site_id=site_id, capacity=capacity
    )

    now = utcnow()
    dialect = session.get_bind().dialect.name
    base = _insert_stmt(dialect)

    created = 0
    rows: list[dict] = []
    for index in range(1, count + 1):
        rows.append(
            {
                "id": uuid.uuid4(),
                "org_id": org_id,
                "site_id": site_id,
                "unit_id": unit_id,
                "code": build_code(index),
                "status": "available",
                "created_at": now,
                "created_by": created_by,
                "updated_at": now,
                "deleted_at": None,
            }
        )
        if len(rows) >= BATCH_SIZE:
            created += _flush(session, base, rows)
            rows = []
    if rows:
        created += _flush(session, base, rows)

    session.commit()
    return GenerateResult(unit_id=unit_id, requested=count, created=created, skipped=count - created)


def _flush(session: Session, base, rows: list[dict]) -> int:
    """执行一批插入，返回实际新增行数。

    用 RETURNING id 统计新增行：ON CONFLICT DO NOTHING 不会返回被跳过的行，
    而 psycopg3 下 executemany 的 rowcount 不可靠（会返回 -1）。
    """
    stmt = (
        base.values(rows)
        .on_conflict_do_nothing(index_elements=["unit_id", "code"])
        .returning(Workstation.__table__.c.id)
    )
    result = session.execute(stmt)
    return len(result.scalars().all())
