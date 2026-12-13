# 工位批量生成与状态维护接口（订单 3214 · S2-SPACE-005）交付说明

## 做了什么

交付一套工位接口与配套数据层，全部代码在 GitHub 公开仓库，以 Pull Request 链接交付（仓库：https://github.com/jiaxinchayedan/clawhunt-3214-workstation-status，PR：https://github.com/jiaxinchayedan/clawhunt-3214-workstation-status/pull/1）。

- 两个接口（`repo/space/api/workstations.py`）：`POST /api/space/units/{unit_id}/workstations/generate` 按单元工位数批量生成工位；`PATCH /api/space/workstations/{workstation_id}` 修改工位状态（维修 / 停用 / 恢复）。
- 两张业务表（`repo/space/models/workstation.py`）：`workstation` 与 `room_state_history`，统一含 id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at；`(unit_id, code)` 上有唯一索引 `uq_workstation_unit_code`。
- 一个 Alembic 迁移（`repo/alembic/versions/0001_workstation_and_room_state_history.py`，revision `0001_ws_rsh`），建表并建 4 个索引。
- 三个服务模块：批量生成、状态变更、房态历史落库（`repo/space/services/`）；状态写入、历史插入、审计调用在同一事务内完成。
- 对接点：审计 `AuditStub` 接口桩、单元工位数夹具桩、租约表只读引用。
- 三组 pytest 用例（29 条）、接口文档 `repo/docs/workstation-api.md`、`repo/README.md`（含四个对接点与已知边界）、`repo/test.log`。

技术栈 FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16（实测环境 Python 3.12.3 与 3.14）；连接串只从环境变量 `DATABASE_URL` 读取（缺省为 SQLite 内存库）；测试数据全部虚构。

## 逐条验收对照

1) **已租工位手工改为空置返回 409**
   怎么满足：`change_workstation_status()` 先按 org/site 条件查工位并加行锁，目标状态为 `available` 且工位「已租」时抛 409 `WORKSTATION_OCCUPIED`，被拒请求不改库、不写历史、不调审计。「已租」的判定条件是 **工位当前 status 为 `occupied`，或存在有效租约**（`lease.status='active'` 且 `deleted_at` 为空，且 org_id / site_id 与当前工位一致），任一成立即拒绝。
   证据：`repo/space/services/workstation_status.py:34`（`select_workstation_for_update`，`SELECT ... FOR UPDATE` 行锁）、`:58`（`has_active_lease`）、`:85`（`is_occupied`）、`:117`（409 判定）、`:152`–`:153`（异常整体回滚）；`repo/tests/test_workstation_status_rules.py:20`（occupied + active 租约 → 409、状态未变、历史 0 行、审计 0 次）、`:41`（无 lease 行仅靠 status=occupied → 409）、`:59`（状态非 occupied 但有 active 租约 → 409）、`:89`（lease 表缺失仍 409 不 500）、`:179`（租约已终止但 status=occupied 仍 409）、`:74`（其他租户的 active 租约不拦）。

2) **每次状态变化都在房态历史中留下记录**
   怎么满足：状态写入后同事务插入一行 `room_state_history`（from_status、to_status、changed_by、changed_at、reason），随后调用审计 `record_audit(event="workstation.status_changed")`，最后统一 `commit()`；任一步抛错整体回滚。
   证据：`repo/space/services/workstation_status.py:129`（插入历史）、`:140`（调用审计）、`:151`（统一 `commit()`）、`:152`–`:153`（异常整体回滚）；`repo/space/services/room_state_history.py:12`；`repo/tests/test_room_state_history.py:14`（历史 +1 且字段正确、审计计数 +1）、`:45`（三次变更三行、顺序正确）、`:57`（审计抛错时 500 且状态与历史同时不落库）。

3) **批量生成接口重复调用是幂等的**
   怎么满足：生成用 `INSERT ... ON CONFLICT (unit_id, code) DO NOTHING` 分批插入（每批 500 行），用 `RETURNING id` 的行数统计 `created`，`skipped = requested - created`；编码从 `WS-001` 起。插入前校验单元归属，跨租户返回 404 而不是 `created=0` 的静默 200。
   证据：`repo/space/services/workstation_generate.py:150`（`_flush`，RETURNING 计数）、`:100`（`generate_workstations`）、`:59`（`ensure_unit_belongs_to_tenant`）；`repo/tests/test_workstation_generate_idempotent.py:30`（首调 created=12 / skipped=0，后两次 created=0 / skipped=12 且总数不变）、`:47`（编码 WS-001…WS-012）、`:59`（唯一索引冲突抛 IntegrityError）、`:77`（跨租户 404 且不产生工位与历史）。

## 运行与验证

```bash
pip install -r requirements.txt
export DATABASE_URL='postgresql+psycopg://<user>:***@<host>:5432/<db>'
alembic upgrade head
uvicorn space.main:app --port 8000
pytest -q
```

已实际执行并留有输出：

- 本地（SQLite 内存库）：`pytest -q` **29 passed**，1 warning（starlette 对 httpx 的弃用提示），见 `repo/test.log`。
- 远程 PostgreSQL 16（`evidence-server/02-pytest-pg16.txt`）：`python -m pytest -q` **29 passed**，1 warning，`PYTEST_EXIT=0`；环境为 PostgreSQL 16.16、Python 3.12.3、psycopg 3.3.10、SQLAlchemy 2.1.10。
- 迁移升降级（`evidence-server/01-alembic-migrations.txt`）：`alembic downgrade -1` → `upgrade head` → `current`（`0001_ws_rsh (head)`），索引清单确认 `uq_workstation_unit_code` 为 `(unit_id, code)` 唯一索引。
- 真实 HTTP 冒烟（`evidence-server/03-http-smoke-and-cross-tenant.txt`，uvicorn + curl + psql）改空置的四种情形为 **3 个 409 加 1 个 200**：① status=occupied 且无 lease 行 → **409** `WORKSTATION_OCCUPIED`，状态未变、历史 0 行；② 工位 available 但有 active 租约 → **409**；③ lease 表缺失且 status=occupied → **409**（不是 500）；④ lease 表缺失且 status=available 改维修 → **200**，历史 1 行（available → maintenance）。
- 并发（同一文件 M1）：事务 A 持行锁 6 秒、PATCH 在 1.5 秒发起 → 被阻塞约 **4.59 秒**后返回 **409**，事务 A 提交后立刻看到新插入的 active 租约，状态未变、历史 0 行；另有两个并发 PATCH 被串行化，两条历史按顺序落库（available → maintenance、maintenance → disabled），最终状态 disabled。
- 生成接口跨租户实测：空库外租户首调 404 且库内 0 行；合法租户首调 `created=12` 后外租户再调 404；重复调用 `created=0, skipped=12`。

## 已知限制

- **与竞标承诺的口径差异**：竞标时写的是「命中有效租约即 409」，即存在有效租约时任何手工目标状态都拦。本次交付按订单原文「已租工位不能手工改为空置」执行，**只拦改为空置**，改维修 / 停用放行并照常写历史与审计。差异仅此一处。
- **单元归属校验的接入前提**：唯一索引不含租户列，因此生成前必须显式校验归属。提供方未实现 `get_unit_tenant` 且库中该单元还没有任何工位时返回 404 `UNIT_NOT_FOUND`、绝不写入。接入真实单元接口前需让提供方实现 `get_unit_tenant(unit_id)`，否则首次批量生成会被 404 拒绝。
- **对接点仍是桩**：审计 SDK 是 `AuditStub`（只记录调用，不落库、不外发）；单元工位数是固定夹具；租约表是只读引用，表名与字段名需与租约工单对齐，租约终止流程不在本单范围；鉴权用请求头占位。
- **软删除工位仍占用编码**：`skipped` 统计的是与唯一索引冲突的行数（含已软删除的工位），不等于现存可用工位数；本单不做编码回收。
- **同状态 PATCH 也会写历史**：例如 available → available 仍会插入一行 `from_status == to_status` 的历史并调一次审计；批量生成不写房态历史、不调审计。
- **行锁的边界**：行锁只阻塞同样锁工位行的并发写。若租约写入方不锁工位行，PATCH 与租约插入之间仍存在漏判窗口，需租约工单配合（写租约时同样锁对应工位行）。
- **并发场景仅在远程 PostgreSQL 16 上验证**：本地 SQLite 不支持行锁（`with_for_update()` 被方言忽略）。

## 回滚方式

- 数据库：`alembic downgrade -1` 回退本单迁移，按 `room_state_history` → `workstation` 逆序删索引与表；本迁移为首个版本（`down_revision=None`），回退后库中不留本单任何表。该命令已在 PostgreSQL 16 上实跑。
- 应用：本单为独立新增模块，回滚只需在 `repo/space/main.py` 中摘掉 `app.include_router(workstations_router)` 一行；不涉及对既有表的数据改写。
