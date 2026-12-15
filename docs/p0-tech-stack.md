# P0 技术栈与实现现状

更新于 2026-12-15。

W0-W7 基础功能已由用户确认本机验收通过，W8/P0 安全、恢复和发布工作仍未完成。

本文记录当前采用的技术、选择理由、实际运行模式和未完成边界。当前项目已经具备 Web、身份、数据、任务和素材/记忆主流程，本文不再作为初始化待办清单使用。

## 1. 技术选择

| 层 | 选择 | 用途和选择理由 |
| --- | --- | --- |
| Web | React + TypeScript + Vite | 单页工作台承载登录、会话、任务、资产、记忆和设置 |
| API 与 Agent | Python + FastAPI + LangGraph | 复用现有 Agent 图、工具注册和流式任务能力 |
| 身份 | Keycloak + OIDC Authorization Code/PKCE | 自托管身份提供方；应用通过 `(issuer, subject)` 映射内部用户，不保存用户密码 |
| 产品数据 | PostgreSQL + SQLAlchemy + Alembic | 用户映射、工作区、会话、消息、任务、事件、资产、记忆和 outbox 的权威来源 |
| Checkpoint | LangGraph SQLite 或 PostgreSQL checkpointer | 本地模式使用 SQLite；Web 持久任务路径使用 PostgreSQL 并按 owner 隔离 thread |
| 后台任务 | Celery + Redis + Transactional Outbox | 数据库提交任务命令后由 dispatcher 发布；Redis 仅负责 broker 通信，任务状态留在 PostgreSQL |
| 对象存储 | 文件系统 adapter 或 S3 API adapter | 文件系统是当前本地配置默认值；单机 P0 的 S3 目标选用 SeaweedFS `weed mini` |
| 向量检索 | Qdrant | 用户记忆向量作为可重建投影，公共知识单独存放并与私有记忆分离 |
| 图像生成 | ComfyUI HTTP API | 执行仓库中的 ComfyUI API 工作流；节点与模型由本机部署提供 |
| 语言/视觉模型 | Ollama 或 OpenAI-compatible API | 支持本地模型以及用户配置的兼容服务 |
| 自动化 | pytest、Ruff、Playwright | 覆盖 Agent/API 契约、owner 边界和浏览器流程；默认回归不依赖 GPU |

## 2. 选择边界

- PostgreSQL 是 Web 产品业务数据的权威存储。Redis 队列状态不能替代任务记录。
- Outbox 让业务事务和任务发布之间有可恢复的持久记录。Worker 处理命令时校验数据库任务状态，并记录事件。
- Qdrant 不作为记忆的唯一权威来源。长期记忆规范文本和启用状态保存在 PostgreSQL，向量投影可重建。
- 对象存储封装在 adapter 后。API 使用数据库中的资产 owner 和 object key 进行授权，不向浏览器公开 bucket key 或预签名 URL。
- SeaweedFS 是单机 P0 的 S3 部署选择。当前 `.env.example` 默认 `OBJECT_STORE_BACKEND=filesystem`，该默认配置不代表已完成 SeaweedFS live 验收。
- Keycloak 是 OIDC 提供方。Web 使用服务端 Cookie 会话与 CSRF 校验；API key 模式保留给终端、开发和自动化场景。
- Ollama、ComfyUI、Qdrant 和模型权重按可信本机或内网服务部署，不由 P0 Web Compose 自动托管或暴露公网。

## 3. 运行模式与默认值

| 配置项 | 仓库默认值 | 说明 |
| --- | --- | --- |
| `AUTH_MODE` | `disabled` | 本地兼容模式映射到 `LOCAL_USER_ID`；Web OIDC 模式需启用数据库配置 |
| `DRY_RUN` | `true` | 本地默认只验证流程，不向 ComfyUI 提交图像任务 |
| `LLM_ENABLED` | `false` | 本地默认不要求启动语言模型服务 |
| `CHECKPOINT_BACKEND` | `sqlite` | 终端和本地模式默认值；Web 持久任务要求 PostgreSQL checkpoint |
| `MEMORY_BACKEND` | `in_memory` | 本地默认值；产品路径由 PostgreSQL 记忆记录与配置的向量投影组成 |
| `KNOWLEDGE_BACKEND` | `in_memory` | 可配置为 Qdrant，公共知识集合独立于用户记忆 |
| `OBJECT_STORE_BACKEND` | `filesystem` | 本地默认值；S3 adapter 由 endpoint、bucket 和凭据配置启用 |

Web 真实任务提交还要求 `P0_DATABASE_URL`、`P0_REDIS_URL`、PostgreSQL checkpoint 和运行中的 dispatcher/worker。仅启动 FastAPI 不会自动启动这些后台进程。

## 4. 仓库内基础设施

`docker-compose.p0.yml` 定义独立的 PostgreSQL 18、Redis 7.4.7 和 Keycloak 26.8.2 服务及命名卷。它与现有开发用 Compose 和 Qdrant 数据分开。PostgreSQL schema 由 Alembic 管理，配置文件使用 `.env.p0`，密钥不应加入版本控制。

`start-dev.ps1` 可按本机配置启动开发环境中的基础设施、API、dispatcher、Worker 和前端。详细变量、参数及安全使用方式见 [README 开发环境说明](../README.md)。仓库外的 ComfyUI 安装、模型目录和运行数据不属于该技术栈清单的提交范围。

## 5. 当前实现与验收状态

| 领域 | 当前状态 |
| --- | --- |
| Web 与用户流程 | W0-W7 基础能力已由用户确认本机验收通过；各阶段的测试数字是原验收日期的记录 |
| OIDC/BFF | 登录、退出、账户切换和会话 API 已实现，CSRF token 在前端内存中保存并随写请求发送 |
| 产品数据 | PostgreSQL repository、迁移、会话/任务/资产/记忆记录和工作区/会话 API 已实现 |
| 任务执行 | Outbox dispatcher、Celery/Redis Worker、LangGraph 任务恢复流程和 SSE 状态接口已实现 |
| LLM 设置 | 按用户保存 OpenAI-compatible profile；API key 加密保存，读取接口只返回是否已配置 |
| 资产与记忆 | owner 校验、文件系统/S3 adapter、资产删除与清理命令、记忆编辑和启用状态接口已实现 |
| 对象存储部署 | 当前本地默认使用文件系统；SeaweedFS `weed mini` 为 P0 S3 目标，live 环境及备份恢复仍需单独验收 |
| 发布保障 | 备份恢复演练、完整故障恢复、保留/配额策略、限流和部署网络审查仍需完成 |

## 6. 尚待完成的技术工作

1. 在独立环境演练 PostgreSQL 和对象存储备份恢复，并记录恢复核验项。
2. 决定资产保留期限、自动清理调度、配额和 API key 生命周期策略。
3. 验证 Worker、Redis、对象存储、Qdrant 和 ComfyUI 故障下的任务状态与恢复路径。
4. 审查 OIDC Cookie、HTTPS 反向代理、服务端口和模型服务网络边界。
5. 对旧 ownerless 记忆与历史 checkpoint 保持隔离，只有明确 owner 映射和备份方案后再单独讨论迁移。

整体组件与数据流见 [系统架构](architecture.md)，产品数据权威和 P0 完成条件见 [P0 产品与数据方案](p0-product-data-plan.md)，具体 HTTP 资源见 [P0 最小接口契约](p0-api-contract.md)。
