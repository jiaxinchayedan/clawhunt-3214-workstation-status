# 远程 PostgreSQL 16 验证证据

验证环境：SSH 连接名 `default`，远程 PostgreSQL 16 主机上的容器 `clawhunt-pg16`（postgres:16，宿主机端口 55432）。
本文件与同目录证据均已脱敏：主机地址、数据库账号与口令不写入交付物，连接串一律用占位写法
`postgresql+psycopg://<user>:***@<host>:55432/clawhunt_3214`，口令来自容器环境变量，不写入仓库。

日志能证明的事实：本次验证新建了独立数据库 `clawhunt_3214`，迁移与测试全部在该库内进行。

| 文件 | 内容 | 结果 |
| --- | --- | --- |
| `00-env.txt` | 容器、Python 与依赖版本、PostgreSQL 版本、连接串占位写法 | — |
| `01-alembic-migrations.txt` | `alembic downgrade -1` → `upgrade head` → `current`，以及表与索引清单 | 成功；唯一索引 `uq_workstation_unit_code (unit_id, code)` 在 PG16 上确认，两轮修复均未改索引定义 |
| `02-pytest-pg16.txt` | 第二轮修复后在 PG16 上重跑 `pytest -q` | **29 passed**，exit 0 |
| `03-http-smoke-and-cross-tenant.txt` | uvicorn + curl + psql 真实调用：H1 跨租户归属、H2 四种情形（3 个 409 + 1 个 200：lease 表缺失且工位为 available 时改 maintenance 返回 200）、M3 负工位数、M1 行锁并发 | 空库外租户首调 404 且 0 行；合法租户首调 200 后外租户 404；occupied/有租约改空置 409；lease 表缺失 409 与 200；负工位数 400；并发 PATCH 被行锁阻塞约 4.59 秒后返回 409 |

本地（Windows，Python 3.14，SQLite 内存库）测试输出见 `../repo/test.log`：29 passed。

已作废文件（保留文件名，内容改为作废说明，不再含连接串与主机信息）：
`01-alembic-upgrade-head.txt`、`02-pytest-pg16-run1-FAILED.txt`、`03-pytest-pg16-final.txt`、`04-downgrade-upgrade-and-http-smoke.txt`——均为更早版本的输出，与当前代码不对应。

关于日志形态的如实说明：各文件中的命令输出段是**按远程终端输出整理转录**的（去掉了 ANSI 颜色码，并按小节重新排版），
不是逐字节的原始终端转储；复审若需要逐字节原始输出，可按各文件顶部列出的命令在远程重跑。
此外，文件在输出前后附加了说明段落（命令清单、结论要点、`PYTEST_EXIT=0` 等），这些段落是本次整理时写入的，不是终端输出。
同一批命令的输出是在同一轮验证中一次性写入本目录的。
