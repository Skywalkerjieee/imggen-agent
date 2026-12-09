# 第二阶段 P0 产品与数据方案

更新日期：2026-12-02  
状态：P0 决策基线已更新；W5 会话/任务 API、Outbox、Worker 已实现，PostgreSQL 实时验收通过；W6 资产/记忆 API 与生命周期已实现并通过离线回归，等待数据库迁移和实时验收；ComfyUI 真实生成、W7 Web 真实接入及用户验收仍待完成

本文定义从本地 Agent 原型升级为可供多个受邀用户使用的单实例产品时，P0 必须具备的产品边界、身份模型、数据归属和验收条件。当前已完成 PostgreSQL/Redis/Keycloak 基础服务、W4 数据 repository/checkpoint 与 S3 adapter、W5 会话/任务 API、Transactional Outbox、Celery Worker、W6 资产/记忆 API 与生命周期实现，以及 W0-W3 Web 实现和自动化测试。真实 Keycloak/SeaweedFS 人工验收、ComfyUI 真实任务链路、W6 PostgreSQL 实时验收和 W7 Web 真实接入仍待完成。它不表示 P0 已完成，也不授权清理现有数据。Web/API/OIDC 的最小边界见 [P0 最小接口契约](p0-api-contract.md)。

## 当前实施状态

| 类别 | 当前结论 |
| --- | --- |
| 已完成 | P0 产品/数据基线；PostgreSQL、Redis、Keycloak 独立 Compose；W4 PostgreSQL repository/checkpoint 与 S3 adapter；W5 会话/任务 API、Outbox、Celery Worker、SSE、PostgreSQL 实时测试；W6 资产/记忆 API 与生命周期代码、离线自动回归；React + TypeScript + Vite Web 骨架、W0-W3 自动化测试 |
| 已锁定 | BFF 服务端会话边界；OIDC Authorization Code + PKCE；私有 S3 API 适配器；本地 P0 对象存储选用 SeaweedFS `weed mini`；Web/API/OIDC 最小接口契约 |
| 待人工验收 | W2 mock 创作流程；W3 本机 Keycloak realm/client 导入、真实登录回调和 BFF Cookie 会话；W4/W6 SeaweedFS live 运行；W5 ComfyUI 真实生成和恢复；W6 PostgreSQL 迁移、实时集成与用户验收 |
| 尚未接入 | W7 Web 真实业务 API 和真实创作 Playwright 链路；W8 产品级安全、备份和发布验收 |

基础设施已启动不等于 P0 产品功能已完成。所有“已完成”项只表示准备、迁移或骨架验收通过，不替代对应切片的业务验收。

## 1. 产品目标

交付一个可在单台主机部署、通过浏览器使用的图像生成与编辑应用。用户登录后拥有独立的会话、任务、记忆和资产；服务端可排队执行耗时图像任务，并可追踪任务状态及失败原因。

典型流程：

1. 用户登录并创建或恢复自己的会话。
2. 上传参考图，提交文生图或图像编辑请求。
3. Agent 检索当前用户的长期偏好和共享知识，形成计划与提示词。
4. 用户查看计划并确认；任务进入持久队列并显示进度。
5. 用户查看、下载或删除私有输入/输出资产，并管理长期记忆。

## 2. P0 范围

### 必须完成

- 邀请制用户开户/启用、OIDC 登录与退出；首期不开放任意公开注册。
- 单实例 Web 客户端：会话列表、对话、参考图上传、计划确认/取消、任务进度、结果查看/下载、记忆搜索/删除。
- 服务端身份与所有权贯穿会话、checkpoint、消息、任务、工具调用、记忆和资产。
- PostgreSQL 作为业务记录的权威存储；数据库迁移可重复、可审计。
- 持久任务执行、状态查询、失败呈现及服务重启后的任务恢复。
- 私有对象存储接口、资产 owner 校验、删除和默认保留策略。
- Qdrant 继续作为向量检索索引；所有用户记忆检索都强制按 owner 过滤，共享知识库与私有记忆分离。
- 单机容器编排、健康检查、备份/恢复说明和基础安全配置。

### 暂不纳入 P0

- 公开自助注册、组织/团队、复杂 RBAC、计费与商业运营后台。
- 多实例高可用、Kubernetes、跨区域存储或分布式 GPU 调度。
- 联网搜索与下载、按任务动态改写工作流、模型生成 ComfyUI 工作流。
- 子 Agent/A2A、MCP 接入、通用上下文压缩。
- 完整的内容审核平台或大规模运维告警系统。

这些项目保留在功能想法池，待 P0 核心用户流程稳定后重新排序。

## 3. 推荐产品与身份方案

- 产品形态：单实例、邀请制、中文 Web 应用。一个部署服务多个相互隔离的个人用户。
- 身份协议：OIDC Authorization Code + PKCE。开发环境使用自托管身份提供方；应用只保存外部身份映射，不自行保存用户密码。
- 外部身份以 `(issuer, subject)` 唯一映射到内部不可变 `user_id`。Email 用于显示/联系，不作为授权主键。
- 后端会话使用安全 Cookie（HttpOnly、Secure、适当 SameSite），浏览器不持久化 bearer API key。
- 最小角色只有 `user` 与 `admin`。管理员能力只通过显式授权的管理路由开放。
- 当前 `AUTH_MODE=api_key` 仅保留开发、自动化和隔离测试用途；不能直接作为公开产品的用户登录方案。

## 4. 数据权威与归属

| 数据 | 权威存储 | owner/访问边界 | 说明 |
| --- | --- | --- | --- |
| 用户及 OIDC 身份映射 | PostgreSQL | user / admin | 内部 UUID；外部 issuer-subject 唯一约束 |
| 会话、消息、会话元数据 | PostgreSQL | user | 规范化保存；按用户查询和分页 |
| LangGraph checkpoint | PostgreSQL | user + session | 使用 PostgreSQL checkpointer；thread/checkpoint 必须绑定用户命名空间 |
| 图像任务及状态事件 | PostgreSQL | user | 状态源，不以 Redis 队列状态作为最终事实 |
| 图片/文件字节 | SeaweedFS `weed mini`（S3 API） | 私有 bucket/key + owner 元数据 | P0 本地实现；API 下载时校验 owner；不公开可枚举对象 URL |
| 资产元数据 | PostgreSQL | user | 对象 key、类型、大小、哈希、保留期限、任务关系 |
| 长期记忆元数据与规范文本 | PostgreSQL | user | 删除、审计、owner 约束和重建向量索引的权威来源 |
| 长期记忆向量 | Qdrant | user filter | 可重建的检索投影；查询必须按 user_id 过滤 |
| 公共知识文档及向量 | 文件/知识源 + Qdrant 独立 collection | 全局只读 | 不得混入用户记忆；保留来源、章节和版本元数据 |
| 队列消息 | Redis | 内部服务 | 只用于调度，不作为任务业务状态权威 |

PostgreSQL 中的约束、服务层 owner 校验和跨用户负向测试需同时存在，不能只依赖前端隐藏数据或向量过滤。

### 4.1 任务一致性

数据库事务提交与消息入队之间使用 Transactional Outbox：业务事务写入 task 和 outbox 事件；dispatcher 再投递到 Redis/Celery。Worker 使用幂等键更新任务状态，避免 API 重试导致重复任务。

建议任务状态：`accepted`、`planning`、`awaiting_confirmation`、`queued`、`running`、`succeeded`、`failed`、`cancelled`。每次状态迁移记录带时间戳的事件。ComfyUI 提交结果不明确时不可盲目自动重试，以免重复消耗 GPU；先记录可恢复状态并要求核实/人工重试。

### 4.2 资产保留建议

P0 初始默认值（上线前应在设置页/隐私说明中明确，并可配置）：

- 输入图和生成结果：30 天；用户可提前删除。
- 原始消息正文：90 天；会话/任务必要元数据：180 天。
- 长期记忆：保留至用户主动删除。
- 应用诊断日志：30 天，避免记录密钥、图像正文和不必要的提示词全文。
- 备份：滚动保留 7-30 天。删除数据从在线服务立即不可见，备份副本在其自然过期后消失；需要在产品说明中讲清楚。

实现前验证对象生命周期与数据库清理行为；删除资产不能留下可访问对象，删除用户时要定义任务、记忆、向量和备份关联的清理顺序。

## 5. 旧数据处理

现有本地 Qdrant、SQLite checkpoint、`data/assets`、ComfyUI 输出及知识库属于现有开发数据，所有权和保留意图不可一概推断。

- 不在 P0 准备阶段删除、覆盖、改集合或自动迁移这些数据。
- 新产品数据使用新的 PostgreSQL schema、Qdrant collection namespace/collection 和对象存储 bucket/prefix。
- 历史数据默认为隔离的只读开发数据；迁移需单独盘点、备份、预览、明确 owner 映射和逐项批准。
- 导入流程必须可重复且只复制，不默认删除源数据；输出导入报告和失败清单。
- 迁移后用 Alice/Bob 类似的双用户负向测试证明数据没有串用。

## 6. 单机部署边界

首期以单主机 Docker Compose 为目标：Web、FastAPI、Worker、PostgreSQL、Redis、OIDC 提供方和 SeaweedFS `weed mini`（S3 API）。现有 Ollama、ComfyUI、Qdrant 可先留在可信本机/内网，通过明确配置连接；它们不得裸露在公网。外部访问时经 HTTPS 反向代理，管理端口不公开。

PostgreSQL、Redis、对象存储必须使用持久卷、健康检查和备份说明。开发 compose 与现有 `docker-compose.yml` 分开，不能复用或重置现有 Qdrant volume。

## 7. P0 实施切片与退出条件

| 切片 | 交付 | 退出条件 | 当前状态 |
| --- | --- | --- | --- |
| P0-0 产品与数据基线 | 本文、技术栈清单、接口契约、威胁/数据边界 | 决策记录完成；未误写为已实现 | 已完成基线更新 |
| P0-1 基础设施与数据层 | 独立 Compose、PostgreSQL schema、迁移工具、备份/恢复演练 | 空环境可启动；迁移可重复；旧数据不受影响 | PostgreSQL/Redis 已投入 W5 业务路径；W5 migration 与 schema check 通过；备份/恢复演练待 P0-6 |
| P0-2 登录与身份 | OIDC、内部用户映射、Cookie/session 安全 | 登录/退出、失效会话、未授权拒绝测试通过 | W3 BFF/OIDC 实现与自动测试已通过；真实 Keycloak 人工验收待完成 |
| P0-3 会话、任务与 Worker | 会话/消息/任务 API、Outbox、持久状态、进度 | 服务重启不丢任务状态；重放不产生重复任务；失败不误报成功 | 实现与自动回归、PostgreSQL checkpoint/任务状态实时测试通过；真实 ComfyUI 生成和用户验收待完成，见 [W5 验收](w5-acceptance.md) |
| P0-4 私有资产和记忆 | SeaweedFS S3 适配器、删除/保留、PG 元数据、Qdrant 投影 | 两用户全路径隔离；删除跨存储一致；索引可重建 | W6 API/生命周期实现与离线回归通过；PostgreSQL 迁移、实时 owner/删除验收和 SeaweedFS live 验收待完成 |
| P0-5 Web MVP | 登录、会话、上传、确认、进度、结果、记忆管理 | 浏览器完整完成文生图与参考图编辑流程 | W0-W3 mock/认证实现已自动化验收；W2/W3 人工验收待完成；W7 连接 W5/W6 真实业务 API |
| P0-6 安全与发布验收 | 限流、审计、备份恢复、HTTPS/私网、运行手册 | 双用户负测、故障恢复、备份恢复、端到端演示均通过 | 未开始 |

P0 完成定义：Alice/Bob 在同一部署中能独立登录、创建会话、提交并追踪真实图像任务、读取/删除私有记忆和资产，不能通过 ID、URL、session、工具参数或历史索引跨用户读取；进程重启、队列重投和 ComfyUI 失败时状态准确；数据有明确保留/删除和备份恢复说明。
