# P0 最小接口契约

更新日期：2026-12-03  
状态：接口边界已锁定；W3 `/auth/*` BFF、W5 会话/任务、W6 资产/记忆和 W7 Web 真实 API 已实现；UI-3 已补齐工作区 CRUD、合并/拆分、会话改名/归档、owner 隔离和游标分页契约，自动化通过，待真实 PostgreSQL 与浏览器人工验收

本文是 React Web、FastAPI BFF、OIDC 会话和私有资产服务的共同边界。它只定义 P0 需要稳定的最小接口，不要求一次性实现全部业务。现有 `/agent/*`、`/memory`、`/assets` 和 `/files` 路由在迁移期间可以继续作为兼容层，但新的 Web 产品面统一使用 `/auth/*` 和 `/api/*`。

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
| `POST` | `/api/tasks/{task_id}/feedback` | body 为 `{"rating": 1-5, "comment": "可选"}`，返回 `204` |

SSE 事件至少包含 `event_id`、`task_id`、`state` 和 `occurred_at`。断线重连使用 `Last-Event-ID`；服务端只返回当前用户任务的事件。旧的 `/agent/stream` 和 `/agent/confirm` 可以在内部适配到这些资源，不要求 Web 直接依赖旧路由。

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

`GET` 经过 owner 校验后流式返回字节；`DELETE` 对用户立即隐藏资产，后端通过事务/outbox 清理对象，重复删除可返回 `204`。任务生成的输出资产由任务服务创建，不允许客户端伪造 `kind=output` 上传。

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

Web MVP 只需要以下读写边界，具体检索参数由服务端限制：

```http
GET /api/memories?query=&kind=&cursor=&limit=20
DELETE /api/memories/{memory_id}
```

查询和删除都按当前会话 owner 执行。记忆组织、重建向量和批量清理属于后台任务，不让浏览器直接调用 Qdrant。

## 6. Web 与 Playwright 约定

- 生产环境使用同源反向代理；开发环境 Vite 代理 `/auth`、`/api` 和 SSE 到 FastAPI。前端请求统一使用 `credentials: "include"`。
- React 的 API client 只处理 JSON、SSE、`401` 跳转登录和错误 envelope；不解析 Keycloak token，也不拼接对象存储 URL。
- Playwright 第一阶段使用可控 mock API：`/auth/session`、`/api/sessions`、`/api/assets`、`/api/tasks` 和 SSE。mock 响应形状必须与本文一致，避免 UI 先绑定临时字段。
- 最小浏览器验收覆盖：未登录跳转、登录回调后的会话恢复、上传参考图、计划确认/取消、任务进度与结果下载、资产删除、Alice/Bob 互相访问资源返回 `404`。
- 真实集成验收沿用已实现的 Keycloak BFF、PostgreSQL session/task repository、Celery/Worker；补齐 SeaweedFS 资产 API 和真实图像任务，再由 W7 将 Web mock 切换到真实 API，不改变已锁定的资源路径。

## 7. 实施顺序

1. 建立 `ObjectStore` adapter 和 SeaweedFS S3 smoke test，先验证私有 bucket、上传、读取、删除和故障清理。
2. 接入 BFF `/auth/*`，完成 Keycloak realm/client、服务端 session、CSRF 和未授权行为。
3. W5 已以 PostgreSQL repository 实现 `/api/sessions`、`/api/tasks`、Transactional Outbox 和 Worker；W6 已实现 `/api/assets`、记忆生命周期与对象存储清理，保留旧路由兼容层，待按 W6 验收文档完成数据库与对象存储 live 验收。
4. Web 保留 mock API 和 Playwright，并已在 W7 增加真实 API 模式；W8 补 Alice/Bob 跨用户隔离与任务恢复端到端验收。

