# P0 最小接口契约

更新于 2026-12-15。

Web/API 主要接口已实现。W0-W7 基础流程已由用户确认本机验收通过，P0/W8 综合安全与发布验收仍未完成。

本文记录 React Web、FastAPI BFF、OIDC 会话、创作任务、LLM 设置、私有资产和记忆接口。新的 Web 产品面使用 `/auth/*` 和 `/api/*`；终端及历史兼容调用仍可使用 `/agent/*`、`/memory*`、`/assets`、`/files` 和 `/tools/*`。基础流程验收不替代 W8 的安全、恢复和发布验收。系统组件见 [系统架构](architecture.md)。

## 1. 共同原则

- 浏览器只使用同源 BFF Cookie 会话；React 不保存长期 bearer token，不把 token 写入 `localStorage` 或 URL。
- 服务端从会话解析 `user_id`。客户端不得提交 `user_id`、owner、任意对象 key 或内部存储路径。
- PostgreSQL 是用户、会话、任务和资产元数据的权威来源；Redis 作为 Celery broker/dispatcher 队列，不作为任务状态源；Qdrant 只保存可重建的检索投影。
- 所有用户绑定资源都按 owner 查询。未拥有资源统一返回 `404`，避免通过 ID 探测其他用户资源是否存在。
- 所有写请求使用 JSON 或 `multipart/form-data`，响应统一为 JSON（下载接口除外）。请求和任务日志关联 `X-Request-ID`、`session_id`、`task_id`。
- P0 不向浏览器发放预签名对象 URL。下载必须经过 API 的身份和 owner 校验。

### 1.1 错误响应

除文件下载外，错误响应使用以下形状：

```json
{
  "error": {
    "code": "task_state_conflict",
    "message": "Task cannot be confirmed in its current state",
    "request_id": "req_01J...",
    "details": {}
  }
}
```

最低状态约定：

| HTTP 状态 | 用途 |
| --- | --- |
| `401` | 未建立有效会话 |
| `403` | CSRF、角色或其他显式权限拒绝 |
| `404` | 资源不存在或不属于当前用户 |
| `409` | 任务/会话状态冲突或幂等键冲突 |
| `413` | 文件或请求超过限制 |
| `415` | 不支持的媒体类型 |
| `422` | 请求字段或业务参数无效 |
| `429` | 限流 |

## 2. OIDC 与 BFF 会话

Keycloak 是 OIDC 提供方；应用只保存 `(issuer, subject)` 到内部 `user_id` 的映射。授权码、state、nonce 和 PKCE verifier 由服务端在登录流程中生成和校验。

| 方法 | 路径 | 结果 |
| --- | --- | --- |
| `GET` | `/auth/login` | 创建 OIDC state/nonce/PKCE 流程并 `302` 到 Keycloak；可选 `switch_account=true` 请求身份提供方重新认证 |
| `GET` | `/auth/callback?code=&state=` | 校验回调，upsert identity，创建服务端 session，设置 Cookie 后重定向到本次登录前的站内目标路由 |
| `GET` | `/auth/session` | 返回当前会话和一次性读入内存的 CSRF token；未登录也返回 `200` 的匿名状态 |
| `POST` | `/auth/logout` | 校验 CSRF，撤销/删除服务端 session，清理 Cookie，返回 `204` |

登录态响应：

```json
{
  "authenticated": true,
  "user": {
    "id": "usr_01J...",
    "display_name": "Alice",
    "email": "alice@example.test",
    "roles": ["user"]
  },
  "csrf_token": "csrf_01J..."
}
```

匿名响应为 `{"authenticated": false, "user": null}`，不包含 CSRF token。生产 Cookie 至少使用 `HttpOnly`、`Secure`、`SameSite=Lax`、`Path=/`；开发环境只允许在明确的本地 HTTP 配置下关闭 `Secure`。除 `GET` 外的浏览器请求携带 `X-CSRF-Token`，值来自当前 `/auth/session` 响应并只保存在 React 内存中。

## 3. 会话、任务和结果

### 3.1 工作区

```http
GET    /api/workspaces
POST   /api/workspaces
PATCH  /api/workspaces/{workspace_id}
DELETE /api/workspaces/{workspace_id}
POST   /api/workspaces/{workspace_id}/merge
POST   /api/workspaces/{workspace_id}/split
```

创建与重命名请求：

```json
{"name": "品牌海报"}
```

同一 owner 下工作区名称唯一，去除首尾空白后长度为 `1..120`。每个用户存在一个默认工作区：首次列出工作区或创建会话时服务端自动保证其存在；默认工作区不能删除，也不能作为合并时被移除的源工作区。

删除非默认工作区时，服务端在同一事务内将其中全部会话（含归档会话）移到默认工作区，再删除源工作区：

```json
{
  "deleted_workspace_id": "9bcd...",
  "moved_session_count": 3
}
```

合并请求将源工作区全部会话移到目标工作区，并删除空源工作区：

```json
{"target_workspace_id": "f34a..."}
```

拆分请求创建新工作区，并仅移动指定的源工作区会话；`session_ids` 必须去重且包含 `1..100` 项：

```json
{
  "name": "春季专项",
  "session_ids": ["ses-uuid-1", "ses-uuid-2"]
}
```

源工作区不存在、目标工作区不属于当前用户，或任一会话不在指定源工作区时统一按 owner 边界返回 `404`。拆分在单个数据库事务内完成，任一会话无效时新工作区和已移动记录全部回滚。

### 3.2 会话

```http
GET /api/sessions?cursor=&limit=20&status=all&workspace_id=
POST /api/sessions
PATCH /api/sessions/{session_id}
GET /api/sessions/{session_id}
```

创建请求最小形状：

```json
{
  "title": "可选的会话标题",
  "workspace_id": "可选；省略时使用默认工作区"
}
```

会话更新支持标题与归档状态，可一次提交一个或两个字段：

```json
{"title": "春季发布主视觉", "archived": true}
```

至少提供一个字段；标题去除首尾空白后长度为 `1..300`，`archived` 必须为布尔值。手动更新标题后服务端设置 `title_is_manual=true`。无标题且未手动命名的会话在首条用户消息提交时，以该消息前 100 个字符生成一次标题；之后不会被普通消息覆盖。

列表响应为会话摘要数组，包含不透明 `id`、`workspace_id`、标题、归档状态、更新时间、图片数和最近任务摘要。`status` 可取 `active`、`archived`、`all`，默认 `all`；`workspace_id` 可选且必须属于当前用户；`limit` 为 `1..100`。分页使用服务端 cursor，有下一页时通过 `X-Next-Cursor` 返回不透明游标，客户端原样作为下一次请求的 `cursor` 参数。Web 管理视图必须继续拉取游标页，不能把首 20 条当成完整工作区数据。

创建、读取、更新、筛选、合并、拆分和删除操作均从服务端会话解析 owner；客户端不得提交 `user_id`。访问其他 owner 的工作区或会话统一返回 `404`。

### 3.3 提交一轮任务

```http
POST /api/sessions/{session_id}/turns
Content-Type: application/json
```

```json
{
  "message": "生成一张夜景城市海报",
  "workflow": "text_to_image_z_image_turbo",
  "input_asset_ids": [],
  "options": {
    "require_confirmation": true
  }
}
```

服务端校验会话 owner、输入资产 owner 和工作流白名单，返回 `202`：

```json
{
  "task": {
    "id": "task_01J...",
    "session_id": "ses_01J...",
    "state": "accepted",
    "created_at": "2026-11-25T12:00:00Z"
  }
}
```

### 3.4 查询、确认、取消和事件

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/tasks/{task_id}` | 返回当前状态、阶段、错误摘要和输出资产摘要 |
| `GET` | `/api/tasks/{task_id}/events` | SSE；发送状态迁移、计划、进度、结果和可恢复警告 |
| `POST` | `/api/tasks/{task_id}/confirm` | body 为 `{"approved": true/false}`；只允许在 `awaiting_confirmation` 状态执行 |
| `POST` | `/api/tasks/{task_id}/cancel` | 请求取消；返回 `202`，最终状态由任务状态机确认 |

SSE 事件至少包含 `event_id`、`task_id`、`state` 和 `occurred_at`。断线重连使用 `Last-Event-ID`；服务端只返回当前用户任务的事件。反馈能力保留在兼容的 `/agent/feedback` 路由中，当前 `/api/tasks/*` 不提供反馈 endpoint。

## 4. 私有资产与对象存储

### 4.1 P0 选型

本地 P0 选用 **SeaweedFS `weed mini`** 作为 S3 API 兼容对象存储，应用侧只依赖 S3 adapter。选择依据是当前单主机、私有 bucket、可替换后端和低迁移成本的约束；MinIO AIStor 不作为当前默认实现，只有在部署/许可边界重新确认后才评估替换。该选择不改变 PostgreSQL 作为资产元数据权威的原则。

### 4.2 公共资产 API

上传使用浏览器友好的 multipart：

```http
POST /api/assets
Content-Type: multipart/form-data
```

字段：`file`（必填）、`kind`（`input` 或 `file`，默认 `input`）。服务端负责大小、媒体类型、哈希和 owner 校验，成功返回 `201`：

```json
{
  "asset": {
    "id": "ast_01J...",
    "kind": "input",
    "content_type": "image/png",
    "size_bytes": 183421,
    "sha256": "...",
    "created_at": "2026-11-25T12:00:00Z",
    "download_path": "/api/assets/ast_01J..."
  }
}
```

```http
GET /api/assets?kind=input&cursor=&limit=20
GET /api/assets/{asset_id}
DELETE /api/assets/{asset_id}
```

`GET` 经过 owner 校验后流式返回字节；成功删除返回 `204`，资源不存在或不属于当前用户时返回 `404`。删除会立即从用户列表隐藏资产，后端通过事务/outbox 清理对象。任务生成的输出资产由任务服务创建，不允许客户端伪造 `kind=output` 上传。

实现补充：上传响应还包含 `filename`、`expires_at` 和可空 `task_id`；文件字节不提供预签名地址。API 默认使用私有本地文件系统 adapter，部署可配置 S3 adapter；S3/SeaweedFS 的 live 服务验收独立记录，不由 API 自动启动。

### 4.3 内部 S3 adapter

业务代码只依赖以下行为，不直接调用 SeaweedFS、MinIO 或 boto3 的服务商扩展：

```text
put(key, stream, content_type, metadata) -> ObjectStat
head(key) -> ObjectStat
get(key) -> ObjectStream
delete(key) -> void
exists(key) -> bool
```

P0 约束：

- bucket 必须私有；`key` 由服务端根据随机 `asset_id` 生成，例如 `assets/{asset_id}/content`。
- PostgreSQL `assets` 记录保存 `owner/user_id`、`object_key`、`kind`、`content_type`、`size`、`sha256`、任务关系和保留期限；客户端永远不能提交 `object_key`。
- 上传顺序为“校验请求 → 写对象 → 写资产元数据”；元数据写入失败必须清理已写对象并记录可重试告警。
- 删除和过期清理必须可重试，并支持孤儿对象扫描；对象存储中的字节不能绕过数据库 owner 校验直接暴露。
- P0 不实现预签名 URL、公开 bucket、跨 bucket 复制或服务商专有生命周期 API。

## 5. 记忆管理最小接口

列表和搜索按当前 owner 执行，`kind` 可取 `preference`、`episodic` 或 `perceptual`。响应包括 `memories` 和可选的 `next_cursor`，并可通过 `X-Next-Cursor` 获取下一页。

```http
GET /api/memories?query=&kind=&cursor=&limit=20
POST /api/memories
PATCH /api/memories/{memory_id}
PATCH /api/memories/enabled
DELETE /api/memories/{memory_id}
```

新增请求接受 `title` 与 `content`，`title` 可省略，`content` 也可使用兼容字段 `text`。新增记录属于用户偏好。

```json
{"title": "偏好厚涂画风", "content": "偏好有笔触感的厚涂插画，避免过度平滑。"}
```

更新请求可以包含 `title`、`content` 或 `enabled` 中的一个或多个字段；仅偏好记忆可编辑。批量状态更新使用 `{"enabled": true}`。删除返回 `204`。所有操作按当前 owner 校验，浏览器不直接访问 Qdrant。向量索引重建和历史数据迁移属于后台/运维流程。

## 6. LLM 配置

用户配置的 OpenAI-compatible LLM profile 由 PostgreSQL 按 owner 保存。API key 加密保存，读取响应只返回 `api_key_configured`，不返回密钥明文。每个用户最多有一个启用配置；启用另一个配置会停用其他 profile。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/api/settings/llm` | 读取当前用户配置列表和启用状态 |
| `POST` | `/api/settings/llm/profiles` | 新建配置，需提供 API key |
| `PUT` | `/api/settings/llm/profiles/{profile_id}` | 修改配置；可提供新 API key 替换已保存密钥 |
| `PATCH` | `/api/settings/llm/profiles/{profile_id}/activation` | 启用或停用配置 |
| `DELETE` | `/api/settings/llm/profiles/{profile_id}` | 删除指定配置 |
| `DELETE` | `/api/settings/llm` | 删除当前用户的全部自定义配置并恢复默认配置路径 |
| `POST` | `/api/settings/llm/profiles/{profile_id}/test` | 测试指定配置的上游连通性 |
| `POST` | `/api/settings/llm/test` | 测试当前启用的自定义配置 |

新建和更新请求使用以下字段。服务端校验绝对 HTTP(S) base URL、模型名和配置名；不接受包含用户名/密码、query、fragment 或 `/chat/completions` 结尾的 base URL。

```json
{
  "name": "my provider",
  "enabled": true,
  "base_url": "https://api.example.test/v1",
  "model": "model-name",
  "api_key": "secret"
}
```

所有写操作通过同源 BFF Cookie 会话认证并校验 CSRF。Profile 的增删改查都按当前 owner 执行。上游连通测试失败时 API 返回网关错误，不会回显密钥。

## 7. Web 与 Playwright 约定

- 生产环境使用同源反向代理；开发环境 Vite 代理 `/auth`、`/api` 和 SSE 到 FastAPI。前端请求统一使用 `credentials: "include"`。
- React 的 API client 只处理 JSON、SSE、`401` 跳转登录和错误 envelope；不解析 Keycloak token，也不拼接对象存储 URL。
- Playwright 第一阶段使用可控 mock API：`/auth/session`、`/api/sessions`、`/api/assets`、`/api/tasks` 和 SSE。mock 响应形状必须与本文一致，避免 UI 先绑定临时字段。
- 最小浏览器验收覆盖：未登录跳转、登录回调后的会话恢复、上传参考图、计划确认/取消、任务进度与结果下载、资产删除、Alice/Bob 互相访问资源返回 `404`。
- Web 已同时提供 mock 和真实 API 模式。真实模式使用 Keycloak BFF、PostgreSQL session/task repository、Celery/Worker 和 owner 校验资产/记忆 API；文件系统是本地默认对象存储，SeaweedFS S3 live 部署单独验收。
- W0-W7 基础流程已由用户确认本机验收通过。后续综合验收按 W8/P0 处理跨用户安全、依赖故障、备份恢复和部署边界。

## 8. 实施状态与后续工作

Web 身份、工作区/会话、任务、SSE、资产、记忆和 LLM profile 路由已实现。W0-W7 用户本机基础验收已通过。P0/W8 的剩余工作包括 SeaweedFS live 环境验证、跨用户负向检查、任务与依赖故障恢复、备份恢复、保留/清理策略以及部署网络审查。接口有变更时，应同步更新前端类型和自动化契约样例。

