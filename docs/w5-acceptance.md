# W5 真人 Agent 任务 API 与持久执行验收

更新日期：2026-12-01  
状态：实现、全量后端回归、PostgreSQL migration/checkpoint 实时验收及 Redis 连通性检查通过；等待真实 ComfyUI 生成链路与用户验收

## W5 范围

W5 把真实会话与 Agent 任务接到 PostgreSQL、Transactional Outbox、Redis/Celery Worker 和
现有 LangGraph/ComfyUI。会话、任务状态、确认决定、取消请求、事件和 Worker 命令以 PostgreSQL
为准；Redis 只负责投递。Web 仍使用 mock，真实页面接入属于 W7；上传参考图和真实资产下载属于 W6。

主要接口：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET/POST` | `/api/sessions` | 按当前 owner 列出或创建会话 |
| `GET` | `/api/sessions/{session_id}` | 读取会话消息与任务 |
| `POST` | `/api/sessions/{session_id}/turns` | 提交一轮任务，支持 `Idempotency-Key` |
| `GET` | `/api/tasks/{task_id}` | 读取任务状态与结果摘要 |
| `POST` | `/api/tasks/{task_id}/confirm` | 持久记录批准或拒绝 |
| `POST` | `/api/tasks/{task_id}/cancel` | 请求取消并返回当前取消进度 |
| `GET` | `/api/tasks/{task_id}/events` | 读取/重连 SSE 任务事件 |

错误使用 `error.code/message/request_id/details` envelope。客户端不能提交 owner；跨 owner 资源
返回 `404`。同一幂等键和相同内容返回原任务，不同内容返回 `409`。重复确认相同决定幂等，冲突决定
返回 `409`。执行中的取消立即显示 `pending`；Worker 只能通过 ComfyUI history 收敛已提交任务，
结果不确定时标记 `reconciliation_required`，绝不盲目再次提交 GPU 任务。

## 前置条件与启动

1. Docker Desktop 已启动；保留现有 P0 PostgreSQL 数据卷。`.env.p0` 中 PostgreSQL 和 Redis 密码已配置。
2. Ollama/LLM、ComfyUI 和所需工作流可用，才能验收图像生成完整链路。只验收队列/会话时可以先提交普通文本问题。
3. 在一个 PowerShell 窗口启动 PostgreSQL 与 Redis：

```powershell
docker compose --env-file .env.p0 -f docker-compose.p0.yml up -d postgres redis
docker compose --env-file .env.p0 -f docker-compose.p0.yml ps
```

4. 在每个运行 API、Worker、Dispatcher 的 PowerShell 窗口，分别载入本地连接配置和临时验收 API key。
   命令不会输出连接串或 key；Alice/Bob key 仅用于本机验收：

```powershell
$dbLine = Get-Content .env.p0 -Encoding utf8 | Where-Object { $_ -match '^P0_DATABASE_URL=' } | Select-Object -First 1
$redisLine = Get-Content .env.p0 -Encoding utf8 | Where-Object { $_ -match '^P0_REDIS_URL=' } | Select-Object -First 1
if (-not $dbLine -or -not $redisLine) { throw 'P0_DATABASE_URL or P0_REDIS_URL is missing from .env.p0' }
$env:P0_DATABASE_URL = $dbLine.Substring('P0_DATABASE_URL='.Length)
$env:P0_REDIS_URL = $redisLine.Substring('P0_REDIS_URL='.Length)
$env:CHECKPOINT_BACKEND = 'postgres'
$env:AUTH_MODE = 'api_key'
$env:API_KEY_USERS = '{"w5-alice-local-key":"alice","w5-bob-local-key":"bob"}'
```

5. 第一次运行或应用有新迁移时执行：

```powershell
conda run --no-capture-output -n imggen-agent python -m pip install -e ".[p0,dev]"
conda run --no-capture-output -n imggen-agent alembic upgrade head
conda run --no-capture-output -n imggen-agent alembic current
conda run --no-capture-output -n imggen-agent alembic check
```

预期当前版本为 `c14a6d9e2f31`；`alembic check` 报告没有待生成迁移。不要执行 `downgrade` 或删除数据库卷。

6. 在三个独立窗口运行下列服务。窗口内都必须先执行第 4 步环境载入：

API：

```powershell
conda run --no-capture-output -n imggen-agent python -m uvicorn app.main:app --loop app.uvicorn_loop:selector_event_loop --port 8000
```

Celery Worker（Windows 使用 `solo` pool）：

```powershell
conda run --no-capture-output -n imggen-agent celery -A app.worker:celery_app worker --pool=solo --loglevel=INFO
```

Outbox Dispatcher：

```powershell
conda run --no-capture-output -n imggen-agent python -m app.task_queue
```

预期 API、Worker 和 Dispatcher 均持续运行；Worker 连接 Redis，API 启动时建立 PostgreSQL LangGraph
checkpointer。任务 API 在 PostgreSQL checkpoint 或 Redis URL 缺失时应快速返回 `503`，不能只留下无人执行的任务。

## 自动化验收

不连接外部服务的 W5 回归：

```powershell
conda run --no-capture-output -n imggen-agent ruff check alembic/env.py app/api/product_routes.py app/main.py app/task_queue.py app/worker.py app/config.py app/db/models.py app/db/repositories.py tests/test_w5_api.py tests/test_w5_live_postgres.py
conda run --no-capture-output -n imggen-agent pytest tests/test_w5_api.py tests/test_w5_live_postgres.py -q
```

预期 API 用例和 Worker 无 Redis 配置导入用例通过；实时 PostgreSQL 用例显示为 skipped。完整后端回归：

```powershell
conda run --no-capture-output -n imggen-agent pytest -q
```

连接已迁移的本机 P0 PostgreSQL 验证迁移字段、并发确认/取消竞争、Worker 去重、Outbox 命令参数、
各阶段取消、ComfyUI history 恢复，以及 PostgreSQL LangGraph checkpoint 关闭后重开和恢复 interrupt：

```powershell
$env:W5_POSTGRES_INTEGRATION = '1'
conda run --no-capture-output -n imggen-agent pytest tests/test_w5_live_postgres.py -q
Remove-Item Env:W5_POSTGRES_INTEGRATION
```

预期实时用例全部通过。若数据库未启动或迁移版本不是 `c14a6d9e2f31`，先按前置步骤修复环境，不能把 skipped 计为通过。

### 本轮验证记录

- 全量后端：`242 passed, 16 skipped`。跳过项均为未启用的其他服务集成测试。
- W5 PostgreSQL 实时用例：`11 passed`，包含迁移字段、并发决策、Outbox/Worker 去重、取消与 ComfyUI history 恢复、PostgreSQL checkpoint 关闭后重开并恢复 interrupt。
- `alembic upgrade head` 到 `c14a6d9e2f31` 成功；`alembic check` 显示没有新的迁移操作。LangGraph checkpointer 自管表已从业务 metadata 差异检查中排除。
- Redis `PING` 成功；使用 Windows Selector loop 启动 API 后，`/health` 返回 `200`。
- 本轮尚未执行 W5-01 至 W5-06 的人工 HTTP/Agent 端到端步骤，也未提交真实 ComfyUI 图像生成任务；请按下文完成用户验收。

## 人工验收用例

下面示例继续使用第 4 步设置的本机 API key。API key 是验收身份，不是 OIDC 浏览器登录验收；W3 负责 Keycloak 登录，W7 才把 Web 页面切换到真实业务 API。

### W5-01 认证、会话与 owner 隔离

```powershell
$aliceHeaders = @{ Authorization = 'Bearer w5-alice-local-key' }
$bobHeaders = @{ Authorization = 'Bearer w5-bob-local-key' }
$aliceSession = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/sessions' -Headers $aliceHeaders -ContentType 'application/json; charset=utf-8' -Body (@{ title = 'W5 Alice 验收' } | ConvertTo-Json -Compress)
$sessionId = $aliceSession.id
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/sessions/$sessionId" -Headers $aliceHeaders
```

预期 Alice 收到 `201`，详情包含同一 `id`、消息/任务数组；未带 Authorization 请求返回 `401` 错误 envelope。用 Bob 访问该 session ID：

```powershell
curl.exe -i -H "Authorization: Bearer w5-bob-local-key" "http://127.0.0.1:8000/api/sessions/$sessionId"
```

预期状态 `404`，响应不透露资源归属。创建请求额外添加 `user_id` 应返回 `422`，并且不能改变服务端 owner。

### W5-02 提交、幂等与事务 Outbox

先确认 API、Worker、Dispatcher 都运行。真实图片计划需 `LLM_ENABLED=true`，ComfyUI 可用，`.env` 中 `DRY_RUN=false`，并且指定一个已安装的工作流；这些值必须在启动三个进程前配置。

```powershell
$turnHeaders = @{ Authorization = 'Bearer w5-alice-local-key'; 'Idempotency-Key' = 'w5-acceptance-turn-001' }
$turnBody = @{
    message = '生成一张蓝绿色极光下的雪山夜景图'
    workflow = 'text_to_image_z_image_turbo'
    input_asset_ids = @()
    options = @{ require_confirmation = $true }
} | ConvertTo-Json -Depth 5 -Compress
$first = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/sessions/$sessionId/turns" -Headers $turnHeaders -ContentType 'application/json; charset=utf-8' -Body $turnBody
$duplicate = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/sessions/$sessionId/turns" -Headers $turnHeaders -ContentType 'application/json; charset=utf-8' -Body $turnBody
$taskId = $first.task.id
if ($duplicate.task.id -ne $taskId) { throw 'Idempotency-Key created a second task' }
```

预期第一次 `202`，重复请求返回相同 task ID。修改 message 后继续使用相同幂等键，预期 `409`。此时 PostgreSQL 中该 task 只对应一条 `task:{taskId}:plan` Outbox 命令，User message、Task、accepted event 和 Outbox 必须在同一事务中提交。

### W5-03 计划确认、拒绝与重复决策

轮询任务状态，并且只有明确进入 `awaiting_confirmation` 才继续确认：

```powershell
$taskUri = "http://127.0.0.1:8000/api/tasks/$taskId"
$deadline = (Get-Date).AddMinutes(7)
do {
    $task = (Invoke-RestMethod -Uri $taskUri -Headers $aliceHeaders).task
    if ($task.state -notin @('accepted', 'planning')) { break }
    if ((Get-Date) -ge $deadline) { throw 'Task planning timed out; inspect API and Worker logs' }
    Start-Sleep -Seconds 2
} while ($true)

if ($task.state -ne 'awaiting_confirmation') {
    $task | Select-Object id, state, stage, error | Format-List
    throw "Expected awaiting_confirmation, got '$($task.state)'. Do not call the confirmation endpoint for this task."
}
$task | Select-Object id, state, stage, plan
```

预期生成类任务先进入 `awaiting_confirmation`，能看到审查后的计划；确认前 ComfyUI 不应收到生成请求。若状态为 `failed`，检查上面输出的 `error` 和 Worker 日志中的 `task_id`；若状态为 `succeeded`，确认该任务确实是图像生成请求，而不是已直接完成的一般对话。修复原因后创建新任务并使用新的 `Idempotency-Key`。`Task is not awaiting confirmation` 表示任务当前不在待确认状态；再次提交确认不会补记批准决定。

批准后立即重复相同确认，再轮询到终态并重复一次相同确认：每次都应返回原 task ID，不应产生第二条 resume 命令或第二次图像生成。使用 PowerShell 对象生成 JSON，并验证相反决定返回 `409`：

```powershell
$confirmUri = "http://127.0.0.1:8000/api/tasks/$taskId/confirm"
$approvedBody = @{ approved = $true } | ConvertTo-Json -Compress
$approved = Invoke-RestMethod -Method Post -Uri $confirmUri -Headers $aliceHeaders -ContentType 'application/json; charset=utf-8' -Body $approvedBody
$sameDecision = Invoke-RestMethod -Method Post -Uri $confirmUri -Headers $aliceHeaders -ContentType 'application/json; charset=utf-8' -Body $approvedBody
if ($sameDecision.task.id -ne $approved.task.id) { throw 'Repeated decision changed the task' }

$deadline = (Get-Date).AddMinutes(10)
do {
    $task = (Invoke-RestMethod -Uri $taskUri -Headers $aliceHeaders).task
    if ($task.state -notin @('queued', 'running')) { break }
    if ((Get-Date) -ge $deadline) { throw 'Task execution timed out; inspect Worker and ComfyUI logs' }
    Start-Sleep -Seconds 2
} while ($true)
if ($task.state -notin @('succeeded', 'failed', 'cancelled')) {
    $task | Select-Object id, state, stage, error | Format-List
    throw "Unexpected final task state '$($task.state)'"
}
$finalRepeat = Invoke-RestMethod -Method Post -Uri $confirmUri -Headers $aliceHeaders -ContentType 'application/json; charset=utf-8' -Body $approvedBody
if ($finalRepeat.task.id -ne $taskId) { throw 'Final repeated decision changed the task' }

$rejectedBody = @{ approved = $false } | ConvertTo-Json -Compress
$conflictObserved = $false
try {
    $null = Invoke-RestMethod -Method Post -Uri $confirmUri -Headers $aliceHeaders -ContentType 'application/json; charset=utf-8' -Body $rejectedBody
} catch {
    if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 409) {
        $conflictObserved = $true
    } else {
        throw
    }
}
if (-not $conflictObserved) { throw 'Expected HTTP 409 for the opposite decision' }
```

另建一条新图像生成任务，等它进入 `awaiting_confirmation` 后用 `@{ approved = $false } | ConvertTo-Json -Compress` 拒绝。预期最终状态为 `cancelled`，不会有 `comfyui_submitted` 事件，也不会调用 ComfyUI。

### W5-04 取消各阶段的语义

自动化实时用例会分别把任务置于 `accepted`、`planning`、`awaiting_confirmation`、`queued`、`running`，再请求取消。预期：未开始的 accepted 可立即 `cancelled`；planning 保持处理中并记录取消请求；待确认或排队任务转入拒绝路径；running 仍显示 `running` 且 `cancel_status=pending`，不能假报停止。重复取消返回相同状态，不重复写命令。

人工检查时，在任务详情的 `awaiting_confirmation` 阶段调用：

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/tasks/$taskId/cancel" -Headers $aliceHeaders
```

预期任务最终取消。运行中的生成可能已到达 ComfyUI，取消接口只记录请求；最终根据实际执行结果转为成功/失败，或要求人工 reconciliation。

### W5-05 SSE、断线续传与资源隔离

任务执行时读取事件流：

```powershell
curl.exe -N -H 'Authorization: Bearer w5-alice-local-key' "http://127.0.0.1:8000/api/tasks/$taskId/events"
```

预期事件具有 `id`、`event`、`data`，按 accepted、planning、plan_ready/confirmation、execution、result 顺序呈现。复制一条已收到的 `id`，使用 `Last-Event-ID` 重新连接：

```powershell
$eventId = '<复制 SSE 中的一条 event id>'
curl.exe -N -H 'Authorization: Bearer w5-alice-local-key' -H "Last-Event-ID: $eventId" "http://127.0.0.1:8000/api/tasks/$taskId/events"
```

预期只返回该事件之后的事件；Alice 的 task ID 或 event ID 用 Bob 请求时均返回 `404`。

### W5-06 Worker 重启与 ComfyUI 结果恢复

实时集成测试覆盖两种确定行为：已有成功 ComfyUI history 时，Worker 从 history 恢复输出并完成任务；history 不存在或结果未知时，任务标为 `reconciliation_required`/失败，并且不再次提交生成。测试会断言每个 prompt ID 只查询 history、提交调用次数为零。

实际服务验收时，观察任务的 `comfyui_submitted` 事件及其 prompt ID。若 Worker 在 ComfyUI 接收任务后退出，重启 Worker 后检查同一任务：若 history 已完成，应收敛为成功；若 history 仍不确定，应显示需要核查，不能自动创建替代任务。检查 Redis/Celery 日志及 ComfyUI history，确认同一恢复过程没有第二个 prompt ID。

## 验收通过条件

- Ruff、W5 API 测试和完整后端回归通过；实时 PostgreSQL 用例全部通过，不能有未解释的失败或 skipped。
- Alembic head/schema、PostgreSQL LangGraph interrupt 恢复、命令去重、并发确认/取消和各阶段取消均通过。
- 本机 API、Redis/Celery、Dispatcher、Worker 真实生成链路与 SSE 事件顺序符合上述步骤；Alice/Bob owner 隔离通过。
- 用户逐项完成 W5-01 至 W5-06 并确认后，才进入 W6。W5 不包含 Web 切换真实 API、参考图上传 API、独立资产下载/删除 API。

