# 系统架构

更新于 2026-12-15。

本文覆盖当前仓库中的 Agent API、Web 产品路径与本地开发模式。

本文说明 ImgGen Agent 的产品定位、主要组件、数据流和部署边界。W0-W7 的基础 Web 流程已由用户于 2026-12-15 确认在本机验收通过。该记录不代表 W8 所列的安全加固、备份恢复和发布验收已经完成。

## 产品定位

ImgGen Agent 是一个本地优先的中文图像创作 Agent，提供浏览器工作台和终端/API 接入。用户通过自然语言描述创作目标，系统结合对话上下文、长期视觉偏好、共享知识和参考图分析形成计划，再按确认设置执行 ComfyUI 图像工作流。

当前 Web 基础流程包括登录与退出、账户切换、主题设置、用户自定义 LLM 配置、普通对话、图像分析/生成/编辑、会话与素材管理，以及长期记忆的新增、编辑、启用、停用、查询和删除。项目面向单实例、自托管和邀请制使用场景，尚未定位为高可用的公有云多租户服务。

## 组件关系

```mermaid
flowchart LR
    Browser[React + TypeScript Web]
    Keycloak[Keycloak OIDC]
    API[FastAPI BFF 与业务 API]
    PG[(PostgreSQL)]
    Redis[(Redis broker)]
    Dispatcher[Outbox dispatcher]
    Worker[Celery worker]
    Graph[LangGraph Agent]
    LLM[OpenAI-compatible LLM / Ollama]
    Vision[视觉模型]
    ComfyUI[ComfyUI]
    Objects[(文件系统或 S3 对象存储)]
    Qdrant[(Qdrant)]

    Browser -->|登录重定向| API
    API <-->|OIDC| Keycloak
    Browser -->|同源 Cookie 与 CSRF| API
    API <--> PG
    API -->|写入任务与 outbox| PG
    Dispatcher -->|读取 outbox| PG
    Dispatcher --> Redis
    Redis --> Worker
    Worker --> Graph
    Graph --> LLM
    Graph --> Vision
    Graph --> ComfyUI
    Graph --> Qdrant
    API --> Objects
    Worker --> Objects
    API --> Qdrant
```

FastAPI 同时承载登录回调、Web 业务 API 和兼容的 Agent API。浏览器使用 `/auth/*` 与 `/api/*`，终端及兼容调用使用 `/agent/*`、`/memory*`、`/assets`、`/files` 和 `/tools/*`。Celery Worker 从持久化任务命令启动 LangGraph，任务状态仍以 PostgreSQL 为准。

## 组件职责

| 组件 | 主要职责 | 代码入口或位置 |
| --- | --- | --- |
| Web 工作台 | 登录界面、会话、任务、素材、长期记忆和设置；提供 mock 与真实 API 模式 | `web/src/app/`、`web/src/features/`、`web/src/shared/api.ts` |
| FastAPI | OIDC/BFF、用户身份解析、产品 API、旧 Agent API、错误封装和请求关联 ID | `app/main.py`、`app/api/`、`app/security/` |
| LangGraph | 意图识别、上下文检索、规划与复核、确认恢复、工具调用和结果分析 | `app/services/agent_graph.py` |
| PostgreSQL | 产品用户映射、工作区、会话、消息、任务、事件、资产和记忆权威记录、outbox；可选作为 checkpoint 存储 | `app/db/`、`app/security/checkpoints.py` |
| Outbox 与 Celery | 在数据库事务后可靠发布任务和资产清理命令；Redis 负责 broker 通信 | `app/task_queue.py`、`app/worker.py` |
| 对象存储 | 输入图、输出图和文件字节；API 先校验 owner，再提供读写或删除 | `app/object_store.py`、`app/product_assets.py` |
| Qdrant | 用户长期记忆的检索投影和独立的共享知识集合 | `app/memory/`、`app/knowledge/` |
| 外部生成服务 | Ollama 或兼容 OpenAI API 的语言模型、视觉模型，以及 ComfyUI 工作流执行 | `app/llm/`、`app/vision.py`、`app/tools/comfyui.py` |

## 核心数据流

### 登录与请求身份

1. 浏览器请求 `/auth/login`，FastAPI 创建 OIDC state、nonce 和 PKCE 参数并重定向到 Keycloak。
2. `/auth/callback` 校验回调并建立服务端会话，浏览器通过 HttpOnly Cookie 访问同源 API。
3. 浏览器写请求从 `/auth/session` 获得内存中的 CSRF token，并通过 `X-CSRF-Token` 发送。
4. API 从服务端会话解析内部用户 ID。资源查询、修改和下载都在服务端按该用户 ID 检查归属。

本地终端模式可以使用固定本地用户或 API key。Web 产品模式使用 OIDC。两种模式都不接受请求体或 Agent 计划自行指定的 owner。

### 图像任务

1. Web 上传参考图到 `/api/assets`，API 校验内容类型、大小和当前用户，并保存资产记录。
2. Web 将消息、工作流选项和资产 ID 提交到 `/api/sessions/{id}/turns`。
3. API 在 PostgreSQL 事务中写入任务和 outbox 事件。dispatcher 将可执行命令投递到 Redis/Celery。
4. Worker 按当前用户和会话恢复 LangGraph checkpoint。Agent 规划、分析参考图，并在需要时等待用户确认。
5. 获得确认后，Worker 通过 ComfyUI 执行工作流，将状态、事件和输出资产写回权威存储。
6. Web 通过任务 API 和 SSE 展示状态，并经 owner 校验后的 API 读取结果图。

任务提交依赖 PostgreSQL checkpoint 与 Redis/Worker 配置。ComfyUI、LLM 和视觉模型是独立服务，实际可用工作流取决于已安装的节点与模型。

### 长期记忆与知识检索

长期记忆的规范文本、owner 和启用状态保存在 PostgreSQL。Qdrant 保存可重建的向量投影，检索时按用户过滤。共享知识文档位于单独知识集合，不与用户记忆合并。投影写入失败时由后台重建能力恢复，业务记录仍以 PostgreSQL 为准。

## 技术选型

| 领域 | 选择 | 使用理由 |
| --- | --- | --- |
| Web | React、TypeScript、Vite | 复用现有前端组件生态，以单页工作台提供会话和创作流程 |
| API 与 Agent | Python、FastAPI、LangGraph | 继续复用已有图像任务编排、流式交互和工具注册能力 |
| 身份 | Keycloak、OIDC Authorization Code + PKCE | 自托管身份提供方，应用维护外部身份到内部用户的映射 |
| 业务数据 | PostgreSQL、SQLAlchemy、Alembic | 持久化资源归属和任务状态，并通过迁移管理 schema |
| 后台任务 | Celery、Redis、Transactional Outbox | Redis 负责投递，PostgreSQL 保持业务状态权威 |
| 文件 | 文件系统或 S3 adapter | 文件系统便于本地开发；单机 P0 的 S3 部署选型为 SeaweedFS `weed mini` |
| 向量检索 | Qdrant | 用户记忆与公共知识分集合检索，向量数据可重建 |
| 图像执行 | ComfyUI | 通过固定工作流和 HTTP API 执行本地图像生成与编辑 |
| 模型接入 | Ollama 或 OpenAI-compatible API | 支持本地模型以及用户配置的兼容服务 |

## 部署与运行模式

| 模式 | 主要配置 | 用途 |
| --- | --- | --- |
| 本地/终端开发 | 默认 `AUTH_MODE=disabled`、`DRY_RUN=true`、SQLite checkpoint、文件系统资产；记忆和知识后端默认内存实现 | 快速运行 API、终端客户端和模拟图像任务 |
| Web mock | Vite 前端与 Playwright mock API | UI 开发和可重复的浏览器自动化 |
| Web 真实业务 | OIDC、PostgreSQL、PostgreSQL checkpoint、Redis、dispatcher、Celery Worker；对象存储可按配置使用文件系统或 S3 | 登录后使用会话、任务、资产、记忆和 LLM 设置 API |

仓库内的 `docker-compose.p0.yml` 提供 PostgreSQL、Redis、Keycloak 基础服务。Ollama、ComfyUI、Qdrant 和模型文件按现有本机/内网配置运行。运行数据、密钥、模型和仓库外 ComfyUI 安装不属于版本库内容。

本地配置的默认值服务于开发兼容性，不代表 Web 产品路径会绕过 PostgreSQL、任务队列或 OIDC 的依赖检查。完整启动步骤见 [README](../README.md)，选型和运行记录见 [P0 技术栈](p0-tech-stack.md)。

## 当前边界与后续工作

- W0-W7 的基础功能已由用户确认本机验收通过，具体运行方式和阶段证据见 [Web 路线图](web-development-plan.md) 与各阶段验收文档。
- 当前目标仍为单实例、自托管和邀请制使用，不包含公开注册、组织级 RBAC、计费、多实例高可用或分布式 GPU 调度。
- W8/P0 发布工作仍需处理跨用户安全回归、备份恢复、故障恢复、运行网络边界、保留策略和部署说明。
- SeaweedFS S3 live 环境、资产自动过期调度、API key 生命周期、配额和限流不应因基础功能验收而视为已完成。
- 旧 ownerless 记忆和未命名空间化 checkpoint 不自动迁移，旧数据处理见 [P0 产品与数据方案](p0-product-data-plan.md)。
