# P0 技术栈准备清单

更新日期：2026-12-02  
状态：PostgreSQL/Redis/Keycloak 基础服务已准备；W4 PostgreSQL repository/checkpoint、W5 会话/任务 API/Outbox/Worker、W6 资产/记忆 API 与生命周期已实现。W6 离线回归通过，待迁移与 PostgreSQL live 验收；真实 ComfyUI 任务、Keycloak 登录、SeaweedFS 对象存储及用户验收仍待完成；Web 真实业务 API 接入属于 W7。

本文对应 [P0 产品与数据方案](p0-product-data-plan.md)。当前已落地 PostgreSQL、Redis、Keycloak 的独立 Compose、环境模板和操作文档。W5 已把 PostgreSQL 和 Redis 接入真实任务后端，W6 已实现私有资产/记忆 API 和生命周期；这不代表 Keycloak 人工验收、SeaweedFS live 资产验收、W6 PostgreSQL 实时验收、Web 真 API 接入或 ComfyUI 真实生成链路已经全部验收。Web/API/OIDC 的共同边界见 [P0 最小接口契约](p0-api-contract.md)。

## 1. 推荐技术栈

| 层 | 推荐 | 用途与选择边界 |
| --- | --- | --- |
| Web | React + TypeScript + Vite | 登录后的工作台、会话、上传、确认、进度和结果；先做单页应用，不引入 SSR 复杂度 |
| API/Agent | 保留 FastAPI + Python 3.12 + LangGraph | 继续复用现有 Agent，不为产品化重写核心图 |
| 登录 | Keycloak + OIDC Authorization Code/PKCE | 自托管开发/演示身份提供方；应用侧使用成熟 OIDC client，不自行处理密码 |
| 业务数据库 | PostgreSQL 18 | 用户映射、会话、消息、任务、资产/记忆元数据和 outbox 的权威来源 |
| ORM/迁移 | SQLAlchemy 2.x + Alembic | typed 数据模型与版本化 schema migration |
| PostgreSQL 驱动 | psycopg 3 | 同步或异步模式根据现有 FastAPI/LangGraph 调用栈做小型验证后选定一种 |
| Agent checkpoint | LangGraph PostgreSQL checkpointer | 用 PostgreSQL 替代当前 SQLite 持久 checkpoint；先验证版本与连接池/迁移方式 |
| 后台任务 | Celery + Redis | 长耗时 ComfyUI 调用在 Worker 执行；Redis 只做 broker，PostgreSQL 保存最终状态 |
| 任务一致性 | PostgreSQL Transactional Outbox | 消除 DB 写入成功但队列投递丢失的窗口；至少一次投递配合幂等处理 |
| 图片/文件 | SeaweedFS `weed mini`（P0 本地）+ S3 API 适配器 | W6 API 已支持私有文件系统/S3 adapter；SeaweedFS live 部署与验收仍待完成。MinIO AIStor 仅作为后续部署替代，需另行评估许可和运维边界 |
| 向量检索 | 继续使用现有 Qdrant | 用户记忆按 owner filter；公共知识保持独立 collection；向量是可重建索引 |
| 本地模型/图像引擎 | Ollama + ComfyUI（现有） | 暂留可信主机/私网，不纳入公网容器网络暴露 |
| 容器/部署 | Docker Compose | 单机 P0；使用独立 P0 compose 文件和命名卷，不触碰现有 Qdrant compose/volume |
| 测试 | pytest、Ruff、Playwright | 后端合同/隔离/故障测试，前端关键旅程和浏览器验收 |
| 运行诊断 | 结构化 JSON 日志 + request/task ID | P0 先保证可关联；指标/Tracing 可在主流程稳定后补齐 |

## 2. 环境核对结果

截至 2026-11-25，本次环境核对结果：

| 项目 | 当前情况 | 准备动作 |
| --- | --- | --- |
| Python | Conda `imggen-agent` 环境存在，Python 3.12.15；本轮当前 shell 仍处于 `base` | 后续 Python 命令统一用 `conda run -n imggen-agent ...` 或先显式激活环境 |
| Agent 依赖 | FastAPI、LangGraph、SQLAlchemy、Alembic、psycopg 与 `.[p0]` 中的 Celery/Redis/PostgreSQL checkpointer 已安装；W5 Worker 无 Redis 配置导入、PostgreSQL checkpoint 重开恢复测试通过 | 真实 ComfyUI 任务执行及重启人工验收待完成 |
| Node/npm | Node.js v26.13.1、npm 11.2.0；根目录 `.node-version` 固定 Node 版本 | `web/` 已初始化 React + TypeScript + Vite，依赖由 `web/package-lock.json` 锁定；lint/build 已通过 |
| Docker CLI/Compose | CLI 29.9.3、Compose 5.7.0 已安装；本次 `docker version` 已通过 | 启动具体服务前仍用 `docker info` 验证 daemon；不得操作现有 Qdrant volume |
| PostgreSQL | `postgres:18` 已拉取；本地 `.env.p0` 已配置；W5 migration 当前为 `c14a6d9e2f31`，`alembic check` 无差异；会话/任务 repository、owner 隔离、Outbox 与 LangGraph PostgreSQL checkpointer 已接入并通过实时测试 | 真实 ComfyUI 生成、Worker 故障恢复和用户验收仍按 [W5 验收清单](w5-acceptance.md) 执行 |
| Redis/Keycloak | 已加入独立 P0 Compose：Redis 7.4、Keycloak 26.8.2、Keycloak 独立 PostgreSQL 18 数据库；Redis `PING` 已通过并作为 W5 Celery broker；Keycloak OIDC/BFF 已实现，真实 realm 登录人工验收仍待完成 | W3 按 [人工验收清单](w3-web-acceptance.md) 完成真实登录；W5 按 [人工验收清单](w5-acceptance.md) 完成 Worker/ComfyUI 验收 |
| 对象存储 | SeaweedFS `weed mini` 已选定；S3 adapter 和 W6 API 生命周期已实现；本地示例配置仍默认 filesystem，SeaweedFS 服务/bucket 未确认启动 | 完成 W4/W6 live SeaweedFS 私有 bucket、上传下载、删除重试及备份/恢复验收 |
| 前端 | `web/` 已有 React + TypeScript + Vite 工作台、W0-W2 mock 业务流程和 W3 OIDC/BFF 客户端边界；Playwright 全量回归通过；真实 OIDC 需按清单人工验收 | W7 将前端从 mock 切换到 W5 任务 API 和 W6 资产/记忆 API |
| 当前数据 | SQLite checkpoint、Qdrant collection、本地 assets 及现有 compose 数据存在 | 不清理、不复用新系统卷；新基础设施使用独立服务名、volume、DB/schema 和 bucket |

版本线按 2026-11-24 核对：Node.js 26 与 24 均处于 LTS，准备基线建议用 26 LTS，并在实施时跑完整前端构建/浏览器测试；PostgreSQL 19 于 2026-11-19 发布。P0 首轮仍建议以 PostgreSQL 18 为保守兼容基线；若选择 19，先做 SQLAlchemy、驱动、LangGraph checkpointer、备份和迁移兼容 smoke test。

## 3. 分阶段准备方法

### 现在即可准备（不改项目运行数据）

1. 保持 `imggen-agent` 为现有后端 Python 环境；检查依赖用 `conda run -n imggen-agent python -m pip check`。
2. 启动 Docker Desktop Linux Engine，执行 `docker info` 和 `docker compose version`。如果 Docker daemon 不可用，先解决 Desktop/WSL2 状态，不要运行任何 volume 清理命令。
3. 为项目准备 Node.js 当前 LTS（推荐 nvm-windows 或官方安装包）；开 Web 子项目时确认 `node --version`、`npm --version`，将 lockfile 纳入版本管理。
4. PostgreSQL、Redis、Keycloak 已建立独立命名：`docker-compose.p0.yml`、`.env.p0.example`、`imggen_agent_p0_*` volumes 和 `imggen_agent_p0` 网络；不触碰当前 Qdrant Compose/volume。
5. P0 进入实施前先建立 Git 仓库/分支和数据备份方案；当前 `D:\ImgGen\agent` 尚非 Git worktree，需单独确认初始版本纳入范围后再初始化，不自动纳入 `.env`、私有数据或模型文件。

### P0-1 数据层启动时准备

1. 当前在独立 compose 中启动 PostgreSQL、Redis 和 Keycloak；SeaweedFS `weed mini` 在 P0-4 加入独立服务。所有服务只绑定开发机 loopback 或内部 Docker network，并配置 healthcheck 和 named volume。
2. PostgreSQL 为 Agent 应用和 Keycloak 建立独立数据库及最小权限账号；密码经本地忽略的 env/secrets 注入，不写进 compose、README 或提交记录。
3. 已增加 SQLAlchemy/Alembic 与 psycopg；初始迁移包含 `users`、`identities`、`sessions`、`messages`、`tasks`、`task_events`、`assets`、`memories`、`outbox_events` 和 owner 索引/约束。
4. 验收空库迁移、重复执行迁移、回滚 SQL 和唯一约束，再接真实 Agent 流程。旧 SQLite/Qdrant/assets 保持不动。
5. 用独立随机测试库跑并发、owner 过滤和迁移测试；不得将开发数据作为迁移测试输入。

6. Redis 仅承担 Celery broker/dispatcher 通道，PostgreSQL 保存任务与命令的最终状态；Keycloak 仅承担 OIDC 身份提供方。旧 Agent 客户端保持兼容，产品 API 由 W5 新增。

### P0-2 登录准备（W3 实现已完成，等待真实服务验收）

1. Realm/client 导入模板位于 `keycloak/import/imggen-realm.json`；OIDC client 为 public client，不含密码或 client secret，回调限定 `127.0.0.1:4173`。
2. FastAPI 验证 issuer、audience、RS256 签名、有效期、nonce、state、浏览器绑定和 PKCE；使用 `(issuer, subject)` 映射内部 UUID，email 不自动合并。
3. Web 使用同源 BFF、HttpOnly 服务端 session Cookie 和内存 CSRF token；本地环境仍需按 W3 文档核对 Cookie、退出/过期行为和反向代理 HTTPS 配置。
4. 后端自动测试覆盖无效/重放回调、nonce、过期会话、CSRF 和同 email 独立 identity；真实 Keycloak 用户与跨业务资源测试在 W3/W8 人工/集成验收完成。

### P0-3 任务队列准备

1. 先定义 PostgreSQL task 状态机及不可变 task ID，再接 Redis/Celery；worker 启动时只认数据库中合法状态。
2. 使用 Outbox dispatcher 投递，设置幂等键、最大并发和明确的失败/取消语义。
3. 为“消息已入队但 worker 重启”“执行中进程退出”“ComfyUI 已提交但响应超时”等场景写故障测试。
4. 对 ComfyUI 不明确的提交结果采用人工核实或可查询 client/task 标识的恢复策略，不做盲目自动重试。

### P0-4 对象存储准备

1. 对象存储使用私有 bucket，应用通过 S3 API adapter 访问；本地 P0 选 SeaweedFS `weed mini`，业务代码只依赖 adapter，不依赖服务商 API。对象 key 使用服务端生成的随机 asset ID，不包含用户原始名称或可推断身份；MinIO AIStor 保留为后续部署替代，切换前必须重新核对许可、鉴权、生命周期和备份恢复。
2. 数据库保存 owner、key、mime、size、hash、created_at、expires_at 和任务关联；下载始终经过 owner 校验。
3. 验证上传大小/格式、删除对象、过期清理、孤儿对象扫描、备份恢复和跨用户 404。
4. 设计 Qdrant 记忆的 PostgreSQL 权威记录与索引重建任务，保证用户删除时可删除向量投影。

### P0-5 Web 准备

React + TypeScript + Vite 骨架已在 `web/` 初始化，保留现有 FastAPI/Python 项目结构。当前已完成 W0 页面外壳和 W1 mock 登录保护、登录/退出、错误边界及 Playwright 验收，但不代表 Web MVP 已完成。后续接入真实 Keycloak/BFF 会话与核心生成任务纵向流程，再按需要选择路由/请求缓存库；保持 API schema 类型可校验，避免先行搭建复杂组件平台。Playwright 至少覆盖登录、上传、计划确认、等待任务、结果下载和记忆删除。

## 4. 依赖引入策略

不要一次性把整套产品依赖塞入现有 Agent 环境。推荐按切片引入并锁定：

- P0-1：`sqlalchemy`、`alembic`、`psycopg`、兼容版本的 LangGraph PostgreSQL checkpointer。
- P0-2：成熟 OIDC client（优先评估 Authlib）及 session/cookie/CSRF 方案。
- P0-3：`celery[redis]`；Redis 作为 broker，不承担业务状态权威。
- P0-4：S3 SDK（如 `boto3`）及对象存储 adapter；契约接口已记录在 [P0 最小接口契约](p0-api-contract.md)，先用契约测试锁定接口，再接 SeaweedFS，不让业务代码依赖具体服务商 API。
- P0-5：React、TypeScript、Vite、Playwright；前端依赖用 lockfile 固定。
- 全程：pytest/Ruff 继续用于后端；关键安全/跨 owner 流程先写测试再接 UI。

安装命令应在确认兼容矩阵后执行，例如：

```powershell
conda run -n imggen-agent python -m pip install sqlalchemy alembic psycopg-binary
```

这只是说明安装位置和方式的示例，不应在当前准备阶段直接执行；实际版本必须由兼容测试和项目依赖锁定决定。生产部署可选 psycopg wheel 或系统 libpq 构建方式，需结合容器镜像验证。

## 5. 最小启动与安全检查

当前 PostgreSQL 切片就绪后的启动和检查流程：

```powershell
Copy-Item .env.p0.example .env.p0
# 编辑 .env.p0，至少替换 P0_POSTGRES_PASSWORD，并同步更新 P0_DATABASE_URL
docker compose --env-file .env.p0 -f docker-compose.p0.yml config
docker compose --env-file .env.p0 -f docker-compose.p0.yml up -d postgres
docker compose --env-file .env.p0 -f docker-compose.p0.yml ps
docker compose --env-file .env.p0 -f docker-compose.p0.yml logs --tail 100 postgres
```

启动已准备的 P0 基础服务：

```powershell
docker compose --env-file .env.p0 -f docker-compose.p0.yml up -d postgres redis keycloak-db keycloak
docker compose --env-file .env.p0 -f docker-compose.p0.yml ps
docker compose --env-file .env.p0 -f docker-compose.p0.yml logs --tail 100 redis keycloak-db keycloak
```

Redis 连通性检查：

```powershell
docker compose --env-file .env.p0 -f docker-compose.p0.yml exec redis redis-cli -a "$env:P0_REDIS_PASSWORD" ping
```

当前已验证 Keycloak 根端点和 `master` discovery 可访问；`imggen` realm 导入定义已准备，但需按 [W3 验收清单](w3-web-acceptance.md) 实际导入并验证业务 realm discovery，不把 admin 密码写入命令历史。禁止对现有 `docker-compose.yml` 做 `down -v`、删除 Qdrant collection/volume，或把现有记忆/资产数据指向新 schema。

## 6. 官方资料

- Node.js Releases: https://nodejs.org/en/about/previous-releases
- PostgreSQL Versioning: https://www.postgresql.org/support/versioning/
- PostgreSQL Downloads: https://www.postgresql.org/download/
- LangGraph Persistence: https://docs.langchain.com/oss/python/langgraph/persistence
- SQLAlchemy: https://docs.sqlalchemy.org/en/20/
- Alembic: https://alembic.sqlalchemy.org/en/latest/
- Keycloak Server Guides: https://www.keycloak.org/guides
- Celery Redis Broker: https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html
- React: https://react.dev/learn
- Vite: https://vite.dev/guide/
- SeaweedFS weed mini: https://github.com/seaweedfs/seaweedfs/wiki/Quick-Start-with-weed-mini
- MinIO AIStor: https://docs.min.io/aistor/
- S3 API: https://docs.aws.amazon.com/AmazonS3/latest/API/Welcome.html
- Qdrant Filtering: https://qdrant.tech/documentation/concepts/filtering/

实施相应切片时重新核对官方支持版本与兼容矩阵，不把滚动文档中的最新版假定为已通过本项目验证。
