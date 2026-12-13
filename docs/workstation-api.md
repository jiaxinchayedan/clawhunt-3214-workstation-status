# 工位接口文档（S2-SPACE-005）

所有接口都在 `/api/space` 前缀下。请求头统一要求：

| 请求头 | 含义 | 说明 |
| --- | --- | --- |
| `X-User-Id` | 当前用户 id | 写入 `created_by` / `changed_by`，鉴权属其他工单，本单用请求头占位 |
| `X-Org-Id` | 组织 id | 租户隔离条件 |
| `X-Site-Id` | 站点 id | 租户隔离条件 |

缺失任一请求头返回 `400`，`detail.code` 为 `MISSING_X_USER_ID` / `MISSING_X_ORG_ID` / `MISSING_X_SITE_ID`。

## 1. POST /api/space/units/{unit_id}/workstations/generate

按单元工位数批量生成工位。编码规则：`WS-001` 起，序号从 1 开始、至少三位补零（`WS-001` … `WS-012`）。

- 幂等：`(unit_id, code)` 上有唯一索引 `uq_workstation_unit_code`，插入用 `INSERT ... ON CONFLICT (unit_id, code) DO NOTHING`，重复调用不会产生新行。
- 归属校验：生成前校验单元归属。请求方 `X-Org-Id` / `X-Site-Id` 与该单元不一致时返回 404 `UNIT_NOT_FOUND`，不静默返回 `created=0`。归属来源：① 提供方实现 `get_unit_tenant(unit_id)` 且返回非空时以其为准；② 否则以库中该单元已有工位（含已软删除）的 `(org_id, site_id)` 为准；③ **两者都没有可靠来源时返回 404 `UNIT_NOT_FOUND`，不写入任何行**（否则外租户可先占坑并永久锁死合法租户）。
- 分批：每批 500 行，单条多值 INSERT。
- 工位数来源：`space/services/unit_capacity.py` 的接口桩（单元接口属其他工单）。

请求体：无。

响应 `200`：

```json
{"unit_id": "unit-demo-001", "requested": 12, "created": 12, "skipped": 0}
```

第二次调用同一单元：

```json
{"unit_id": "unit-demo-001", "requested": 12, "created": 0, "skipped": 12}
```

`skipped` 统计的是与唯一索引 `(unit_id, code)` 冲突而被跳过的行数（含已软删除的工位），不等于「现存可用工位数」。

错误：

| 状态码 | detail.code | 场景 |
| --- | --- | --- |
| 404 | `UNIT_NOT_FOUND` | 单元工位数接口桩查不到该单元、该单元不属于请求方 org/site（跨租户同 `unit_id`）、或既无提供方归属声明、库中该单元也没有任何工位可作归属依据 |
| 400 | `INVALID_WORKSTATION_COUNT` | 单元工位数为负（`count < 0`）；`count = 0` 正常返回 200 `created=0` |
| 400 | `MISSING_*` | 缺少请求头 |

## 2. PATCH /api/space/workstations/{workstation_id}

修改工位状态（维修 / 停用 / 恢复）。

请求体：

```json
{"status": "maintenance", "reason": "灯带更换"}
```

- `status` 只允许 `maintenance`、`disabled`、`available`；传 `occupied` 等其他值返回 `422`，`detail.code = INVALID_TARGET_STATUS`。
- `reason` 可选，最长 500 字符。
- 目标状态不在允许集合内时，服务层直接拒绝（不是靠 pydantic 枚举），保证错误体统一。

响应 `200`：

```json
{
  "id": "…",
  "org_id": "org-demo-0001",
  "site_id": "site-demo-0001",
  "unit_id": "unit-demo-001",
  "code": "WS-001",
  "status": "maintenance"
}
```

错误：

| 状态码 | detail.code | 场景 |
| --- | --- | --- |
| 409 | `WORKSTATION_OCCUPIED` | 目标状态是 `available`（空置）且该工位「已租」——即**工位 `status='occupied'`，或存在有效租约**（`lease.status='active'` 且 `deleted_at` 为空，且租约 `org_id` / `site_id` 与当前工位一致），两者任一成立即 409。空置只能由租约终止流程释放。改 `maintenance` / `disabled` 不返回 409。`lease` 表缺失或查询失败时按「无有效租约」处理、**不返回 500**，此时仍按 `status='occupied'` 判定 |
| 404 | `WORKSTATION_NOT_FOUND` | 工位不存在、已软删除，或不属于当前 org/site |
| 422 | `INVALID_TARGET_STATUS` | 目标状态不在 `maintenance` / `disabled` / `available` 内 |

### 状态规则

- 工位 `status` 取值：`available`、`occupied`、`maintenance`、`disabled`。
- `occupied` 只能由租约流程写入，本接口不接受它作为目标值。
- 「已租」的判定：**工位 `status='occupied'`，或存在有效租约**（`lease.status='active'` 且 `deleted_at` 为空，且租约 `org_id` / `site_id` 与当前工位一致），两者任一成立即视为已租。
- 已租工位**不能手工改为空置**，目标状态为 `available` 时返回 409 `WORKSTATION_OCCUPIED`；空置只能由租约终止流程释放（该流程同时把 `status` 改回 `available`）。
- 判定不依赖租约表：`lease` 表缺失、查询失败、或该工位没有 `lease` 行时，只要 `status='occupied'` 就仍然返回 409，且接口不会 500（查询失败按「无有效租约行」处理）。
- 其他租户名下的 active 租约不算本工位的有效租约（租约查询带 `org_id` / `site_id` 过滤）。
- 已租工位改 `maintenance`（维修）、`disabled`（停用）**允许**，正常改状态、写房态历史、调审计。
- 租约 `status` 不是 `active`、或 `deleted_at` 非空时，视为无有效租约；但工位 `status` 仍为 `occupied` 时改空置照样 409。

### 与竞标承诺的差异（口径说明）

竞标提案（`20-proposal.md`）写的是「命中有效租约即 409」，即存在有效租约时拒绝任何手工目标状态（含维修、停用）。
本次交付按订单原文执行：订单写的是「已租工位不能手工改为空置，只能通过租约终止释放」，因此只拦 `available`，维修与停用放行。
两者差异仅此一处，其余状态规则不变；如需回到竞标口径，只需把 `space/services/workstation_status.py` 中 `to_status == "available" and is_occupied(...)` 的条件去掉目标状态判断。

### 事务与审计

一次 PATCH 在同一个数据库事务内完成：

1. 更新 `workstation.status`、`updated_at`；
2. 插入一行 `room_state_history`（`from_status`、`to_status`、`changed_by`、`changed_at`、`reason`）；
3. 调用审计 SDK `record_audit(event="workstation.status_changed", ...)`；
4. 提交。

任一步抛错则整体回滚，状态与历史都不落库。被 409/404/422 拒绝的请求同样不写历史、不调审计。

两条补充口径：

- **同状态 PATCH 也会写历史**：例如 `available → available`，仍会插入一行 `from_status == to_status == 'available'` 的 `room_state_history`，并调用一次审计。接口不做「状态没变就跳过」的短路。
- **批量生成不写房态历史**：`POST /units/{unit_id}/workstations/generate` 只写 `workstation` 表，**不写** `room_state_history`，也不调审计（新建工位不是状态变更）。

并发口径：读取工位时使用 `SELECT ... FOR UPDATE` 行锁（`with_for_update()`；SQLite 等不支持行锁的方言自动忽略），行锁在查租约之前获取，因此并发插入的 active 租约在本次请求查租约时已可见。锁在事务提交时释放。

## 3. GET /healthz

存活探针，返回 `{"status": "ok"}`。
