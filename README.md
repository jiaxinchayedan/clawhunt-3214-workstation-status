# 会员空间平台 · 工位批量生成与状态维护（S2-SPACE-005）

本仓库只包含工位相关接口：批量生成、状态维护、房态变更历史。测试数据全部虚构，不含任何真实个人信息或企业信息。

## 目录

```
space/
  main.py                          FastAPI 入口（uvicorn space.main:app --port 8000）
  db.py                             引擎与会话，连接串只从环境变量 DATABASE_URL 读取
  api/workstations.py               两个工位接口
  api/deps.py                       请求头上下文（用户 / 组织 / 站点）
  models/workstation.py             workstation 与 room_state_history 两张表
  models/lease.py                   租约表只读引用（不参与本单迁移）
  services/workstation_generate.py  批量生成（幂等）
  services/workstation_status.py    状态变更（同事务写历史 + 调审计）
  services/room_state_history.py    房态历史落库
  services/audit.py                 审计 SDK 接口桩 AuditStub
  services/unit_capacity.py         单元工位数接口桩
alembic/                            迁移脚本（0001_ws_rsh）
tests/                              三组 pytest 用例
docs/workstation-api.md             接口文档
test.log                            本地 pytest 真实输出
```

## 运行

```bash
pip install -r requirements.txt
export DATABASE_URL='postgresql+psycopg://user:***@host:5432/db'   # 缺省为 SQLite 内存库
alembic upgrade head
uvicorn space.main:app --port 8000
```

配置与密钥只从环境变量读取：`DATABASE_URL`、`AUDIT_SDK_FACTORY`、`UNIT_CAPACITY_FACTORY`、`UNIT_CAPACITY_FIXTURE`。

## 测试

```bash
pytest -q
```

测试库由 `DATABASE_URL` 决定：缺省 SQLite 内存库；指向 PostgreSQL 16 时在 PG 上真实执行（`tests/conftest.py` 用 `Base.metadata.create_all` 建表，含只读引用的 `lease` 表）。

三组用例：

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_workstation_status_rules.py` | 验收 1：已租工位手工改为空置返回 409；改维修 / 停用放行 |
| `tests/test_room_state_history.py` | 验收 2：状态变化写历史、同事务回滚 |
| `tests/test_workstation_generate_idempotent.py` | 验收 3：批量生成幂等、唯一索引 |

## 状态规则与口径差异

- 工位 `status` 取值：`available`、`occupied`、`maintenance`、`disabled`；`occupied` 只能由租约流程写入。
- 手工目标状态只允许 `maintenance`、`disabled`、`available`。
- **已租工位不能手工改为空置**：目标状态为 `available` 且该工位「已租」时返回 409 `WORKSTATION_OCCUPIED`，空置只能由租约终止流程释放。
  「已租」的判定条件是 **工位当前 `status` 为 `occupied`，或存在有效租约**（`lease.status='active'` 且 `deleted_at` 为空，且租约的 `org_id` / `site_id` 与当前工位一致）——两者任一成立即拒绝。
  判定**不依赖租约表**：租约表缺失、查询失败、或该工位没有 `lease` 行时，只要 `status='occupied'` 就仍然返回 409；此时接口不会 500。
- 被 409 拒绝的请求不改库、不写房态历史、不调审计。
- **已租工位改维修（`maintenance`）、停用（`disabled`）允许**，正常改状态、写房态历史、调审计。
- 租约 `status` 非 `active` 或 `deleted_at` 非空时，视为无有效租约；但**工位 `status` 仍为 `occupied` 时改空置照样 409**（空置只能由租约终止流程释放，该流程同时把状态改回 `available`）。

与竞标承诺的差异：竞标提案（`bids/2026-12-13-p3214-workstation-status/20-proposal.md`）写的是「命中有效租约即 409」，即存在有效租约时拒绝任何手工目标状态。
本次交付按订单原文执行——订单写的是「已租工位不能手工改为空置，只能通过租约终止释放」，因此只拦 `available`，维修与停用放行。差异仅此一处。

## 对接点（其他工单）

### 1. 审计 SDK

本单使用 `space/services/audit.py` 的 `AuditStub`，只记录调用，不落库、不外发。真实 SDK 就绪后，设置环境变量

```
AUDIT_SDK_FACTORY="audit_sdk.client:create_client"
```

`get_audit_client()` 会 import 该模块并调用工厂函数，返回对象需实现：

```python
def record_audit(
    *,
    event: str,            # 本单固定传 "workstation.status_changed"
    org_id: str,
    site_id: str,
    actor_id: str,         # 当前用户 id
    resource_type: str,    # "workstation"
    resource_id: str,      # 工位 id（字符串）
    payload: dict,         # {"from_status": ..., "to_status": ..., "reason": ...}
    session: Session,      # 当前事务的 SQLAlchemy Session，便于同事务落库
) -> None
```

调用发生在状态更新与历史插入之后、`commit()` 之前，因此 SDK 抛错会让状态与历史一起回滚。替换点只有 `space/services/audit.py::get_audit_client`。

### 2. 租约表（只读引用）

`space/models/lease.py` 只用于「是否存在有效租约」的只读查询：

```sql
SELECT id FROM lease
WHERE workstation_id = :ws_id AND org_id = :org_id AND site_id = :site_id
  AND status = 'active' AND deleted_at IS NULL
```

租约表不属本单迁移，由测试夹具建表并写入固定数据。真实环境请把 `__tablename__` 与字段名（`workstation_id`、`org_id`、`site_id`、`status`、`deleted_at`）对齐到租约工单的实际表结构；`lease` 的主键/审计字段本单不读取。租约终止流程本身不在本单范围内。

**409 的判定条件**（`space/services/workstation_status.py::is_occupied`）：工位 `status='occupied'` **或** 命中上面这条有效租约查询，两者任一成立且目标状态为 `available` 时返回 409 `WORKSTATION_OCCUPIED`。

**lease 表缺失或查询失败时**：查询放在 SAVEPOINT 内并捕获 `SQLAlchemyError`，按「无有效租约行」处理，接口**不会 500**；此时仍按 `workstation.status='occupied'` 判定，只有工位状态不是 `occupied` 且查不到有效租约时才放行改空置。租约查询带 `org_id` / `site_id` 过滤，其他租户名下的 active 租约不会让本租户收到 409。

### 3. 空间单元工位数

`space/services/unit_capacity.py` 提供 `get_workstation_count(unit_id) -> int | None`。当前是固定夹具：

```
UNIT_CAPACITY_FIXTURE='{"unit-demo-001": 12}'   # 可选，覆盖默认夹具
UNIT_CAPACITY_FACTORY="space_units.client:create_provider"   # 真实实现就绪后替换
```

### 4. 鉴权

`space/api/deps.py` 从请求头 `X-User-Id` / `X-Org-Id` / `X-Site-Id` 取上下文。统一鉴权中间件就绪后，替换这三个依赖即可，路由签名不变。

## 回滚

```bash
alembic downgrade -1     # 删除 workstation 与 room_state_history 两张表及其索引
```

生成接口幂等，重复调用不产生脏数据。

## 已知边界

- **跨租户同 `unit_id`（S2）——无可靠归属来源时拒绝，不放行**：唯一索引建在 `(unit_id, code)` 上、不含 `org_id` / `site_id`，因此生成前必须显式校验单元归属，规则如下：
  1. 单元工位数提供方实现了 `get_unit_tenant(unit_id)` 且返回非空 → 以它为准，不一致即 404；
  2. 否则以库中该单元已有工位（含已软删除）的 `(org_id, site_id)` 为准，不一致即 404；
  3. **两者都没有可靠来源时返回 404 `UNIT_NOT_FOUND`，绝不写入。**

  第 3 条是硬规则，不是可选项。实测后果：如果在没有归属来源时放行，外租户可以先用同一个 `unit_id` 把 12 个工位写进库（返回 `200 {"created":12}`），此后**合法租户**的调用会被判成跨租户并**永久返回 404 `UNIT_NOT_FOUND`**，库里全部工位都归外租户所有——即外租户先占坑、合法租户被锁死。修好后实测：空库下外租户首调返回 404 且库内 0 行；合法租户首调成功后，外租户再调返回 404。

  请求方与该单元不一致时统一返回 **404 `UNIT_NOT_FOUND`**（与「查不到」语义一致），不返回 `created=0` 的静默 200，也不产生任何工位与房态历史。合法租户若接入了真实的单元接口，请让提供方实现 `get_unit_tenant(unit_id)`；在此之前，没有归属来源的首次生成会被 404 拒绝。
- **`created` / `skipped` 口径（S3）**：`skipped` 统计的是与唯一索引 `(unit_id, code)` 冲突而被跳过的行数，**包含已软删除的工位**，因此 `skipped` 不等于「现存可用工位数」。例如软删除 `WS-001` 后再生成，会得到 `created=0, skipped=12`，而库中总数 12、可用 11。唯一索引不含 `deleted_at` 是合同约定（`uq_workstation_unit_code (unit_id, code)`），本单不做编码回收；软删除工位的编码回收属空间模块，不在本单范围。
- 工位状态 `occupied` 由租约流程写入，本单只读不改。
- 金额字段本单不涉及。
