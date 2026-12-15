# W6 私有资产与记忆生命周期验收

更新日期：2026-12-02  
用户已于 2026-12-02 确认 W6 阶段验收通过，并于 2026-12-15 再次确认 W0-W7 基础流程通过。以下记录保留本阶段实际运行的自动化/live 检查结果；未运行的环境专项继续列为 W8 集成验收风险，不阻塞本阶段签收。

## 验收范围

W6 实现私有资产上传、列表、读取/下载和删除；资产元数据以 PostgreSQL 为准；任务生成结果可保存为与 task 关联的 output asset；资产删除立即对用户隐藏，再经 Transactional Outbox 异步清理对象；长期记忆由 PostgreSQL 保存并按 owner 查询/删除，Qdrant 只作为可重建投影。

API：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/api/assets` | multipart 上传 `input` 或 `file` |
| `GET` | `/api/assets?kind=&cursor=&limit=` | 当前用户资产列表 |
| `GET` | `/api/assets/{asset_id}` | owner 校验后的私有下载/读取 |
| `DELETE` | `/api/assets/{asset_id}` | 软删除并排队清理对象，返回 `204` |
| `GET` | `/api/memories?query=&kind=&cursor=&limit=` | 当前用户记忆列表/搜索 |
| `DELETE` | `/api/memories/{memory_id}` | 删除 PostgreSQL 权威记录并清理投影 |

输出资产不允许通过公开上传 API 伪造，只能由任务执行服务登记。默认本地配置为 filesystem adapter；它可用于验收 API 行为，但不等同 SeaweedFS `weed mini` 的真实 S3/live 验收。若切换 S3，需先启动私有 bucket 并正确设置 `OBJECT_STORE_*`。

保留策略目前尚未由用户确认：`ASSET_RETENTION_DAYS` 未设置时默认为 `None`，新资产不会自动带到期时间；设置该变量后，资产创建时会记录到期时间。`expire-assets` 提供 preview/apply 运维命令，但当前没有内置定时调度器。生产启用前应先确认保留天数和调度频率，首次验收只运行 preview。

## 当前验证记录

- 完整后端回归：`248 passed, 17 skipped`。跳过项为显式 opt-in 的外部服务集成用例，包括 W6 PostgreSQL/S3 live 检查；因此不代表这些 live 项已通过。
- W6 相关回归：`43 passed, 2 skipped`；静态检查覆盖的 W6 模块 Ruff 通过。`app/services/agent_graph.py` 单文件另有 5 个 BLE001 宽泛异常捕获告警（位于可选记忆/RAG/图像分析分支）；忽略该规则后其他 Ruff 检查通过。
- Alembic revision graph：`42f19a8c6d31 (head)`。这是代码中的迁移 head 检查，不代表本机 PostgreSQL 已升级。
- 本轮未运行 `alembic upgrade head`，未启用 `W6_POSTGRES_INTEGRATION`，也未修改 `.env.p0` 指向的数据库或对象数据。

## 前置准备与迁移

1. 确认 Docker Desktop 和 P0 PostgreSQL 正常运行；保留现有数据卷。W6 实时用例会写入随机测试用户、资产、任务、记忆和 outbox 行，并在 `finally` 中清理测试记录。先确认目标数据库是本机 P0 验收库，不要对生产或唯一数据副本运行。
2. 在 `D:\ImgGen\agent` 打开 PowerShell，安装当前代码依赖：

```powershell
conda run --no-capture-output -n imggen-agent python -m pip install -e ".[p0,dev]"
```

3. 从本地 `.env.p0` 载入数据库 URL，不回显连接串：

```powershell
$line = Get-Content .env.p0 -Encoding utf8 | Where-Object { $_ -match '^P0_DATABASE_URL=' } | Select-Object -First 1
if (-not $line) { throw 'P0_DATABASE_URL is missing from .env.p0' }
$env:P0_DATABASE_URL = $line.Substring('P0_DATABASE_URL='.Length)
```

4. 先检查当前版本，再应用新增迁移。预期 head 为 `42f19a8c6d31`，`alembic check` 显示没有待生成迁移：

```powershell
conda run --no-capture-output -n imggen-agent alembic current
conda run --no-capture-output -n imggen-agent alembic upgrade head
conda run --no-capture-output -n imggen-agent alembic current
conda run --no-capture-output -n imggen-agent alembic check
```

新迁移只给 `assets` 增加 `filename`、`deleted_at` 和 `(deleted_at, expires_at)` 索引，不清理或搬迁已有对象。不要执行 `downgrade`、`docker compose down -v` 或数据库卷清理命令。

## 自动化验收

离线资产 adapter、W6 PostgreSQL 用例（默认跳过）及相邻 W4/W5/记忆兼容回归：

```powershell
conda run --no-capture-output -n imggen-agent ruff check alembic/versions/42f19a8c6d31_w6_asset_lifecycle.py app/api/assets_routes.py app/api/product_routes.py app/config.py app/db/identity.py app/db/models.py app/db/repositories.py app/main.py app/maintenance.py app/memory/postgres.py app/memory/store.py app/object_store.py app/product_assets.py app/rebuild_memory_projection.py app/task_queue.py app/tools/comfyui.py app/worker.py tests/test_w6_storage.py tests/test_w6_live_postgres.py
conda run --no-capture-output -n imggen-agent ruff check --ignore BLE001 app/services/agent_graph.py
conda run --no-capture-output -n imggen-agent pytest tests/test_w6_storage.py tests/test_w6_live_postgres.py tests/test_w4_storage.py tests/test_w4_live_s3.py tests/test_w5_api.py tests/test_memory.py tests/test_memory_api.py tests/test_assets.py -q
```

预期无外部服务用例通过；未启用 SeaweedFS S3 或 PostgreSQL 时，相关测试会标记 skipped。skipped 只代表未运行，不得记为 live 验收通过。完成迁移后，在确认当前 shell 的 `P0_DATABASE_URL` 指向本机验收库的前提下，运行 W6 PostgreSQL 实时用例：

```powershell
$env:W6_POSTGRES_INTEGRATION = '1'
conda run --no-capture-output -n imggen-agent pytest tests/test_w6_live_postgres.py -q
Remove-Item Env:W6_POSTGRES_INTEGRATION
```

预期 `1 passed`。用例覆盖 Alice/Bob 资产与记忆隔离、文件和图片上传、非法图片/伪造 output/超限拒绝、输出资产与 task 关联及重复写幂等、记忆权威删除、资产软删除，以及对象清理失败重试后完成和敏感元数据清除。

最后运行完整后端回归：

```powershell
conda run --no-capture-output -n imggen-agent pytest -q
```

记录实际 `passed / skipped / failed` 数量；不得把任何失败或未启用的 live 测试记为通过。

## 人工 API 验收

### W6-01 上传、元数据和私有读取

本机验收 API 使用临时 API key，不代表 W3 OIDC 浏览器登录。若 API 与 Worker 分开启动，每个窗口都要载入相同数据库/对象存储配置。当前 PowerShell 窗口执行：

```powershell
$line = Get-Content .env.p0 -Encoding utf8 | Where-Object { $_ -match '^P0_DATABASE_URL=' } | Select-Object -First 1
if (-not $line) { throw 'P0_DATABASE_URL is missing from .env.p0' }
$env:P0_DATABASE_URL = $line.Substring('P0_DATABASE_URL='.Length)
$env:AUTH_MODE = 'api_key'
$env:CHECKPOINT_BACKEND = 'postgres'
$env:API_KEY_USERS = '{"w6-alice-local-key":"w6-alice","w6-bob-local-key":"w6-bob"}'
$env:OBJECT_STORE_BACKEND = 'filesystem'
conda run --no-capture-output -n imggen-agent python -m uvicorn app.main:app --loop app.uvicorn_loop:selector_event_loop --port 8000
```

确认 API 正常后，在另一个 PowerShell 窗口设置：

```powershell
$aliceHeaders = @{ Authorization = 'Bearer w6-alice-local-key' }
$bobHeaders = @{ Authorization = 'Bearer w6-bob-local-key' }
$imagePath = 'D:\path\to\a-small-test-image.png'
if (-not (Test-Path -LiteralPath $imagePath)) { throw 'Set $imagePath to an existing PNG or JPEG test image' }
$upload = curl.exe -sS -H 'Authorization: Bearer w6-alice-local-key' -F "file=@$imagePath" -F 'kind=input' http://127.0.0.1:8000/api/assets | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Asset upload request failed' }
$asset = $upload.asset
$asset | Select-Object id, kind, filename, content_type, size_bytes, sha256, expires_at, download_path | Format-List
```

预期 HTTP `201`，kind 为 `input`，大小/hash 与本地文件一致；响应只有 API 下载路径，不包含对象 key 或公开 URL。执行以下下载并比对哈希：

```powershell
$downloadPath = Join-Path $env:TEMP "w6-$($asset.id).png"
curl.exe -sS -H 'Authorization: Bearer w6-alice-local-key' -o $downloadPath "http://127.0.0.1:8000/api/assets/$($asset.id)"
if ($LASTEXITCODE -ne 0) { throw 'Asset download failed' }
$sourceHash = (Get-FileHash -LiteralPath $imagePath -Algorithm SHA256).Hash.ToLowerInvariant()
$downloadHash = (Get-FileHash -LiteralPath $downloadPath -Algorithm SHA256).Hash.ToLowerInvariant()
if ($sourceHash -ne $downloadHash -or $sourceHash -ne $asset.sha256) { throw 'Downloaded asset hash mismatch' }
```

### W6-02 Owner 隔离与上传边界

用 Bob 读取 Alice 的 asset ID，必须得到 `404`；Alice 的列表应包含刚上传资产，Bob 的列表不得包含：

```powershell
curl.exe -sS -o NUL -w '%{http_code}' -H 'Authorization: Bearer w6-bob-local-key' "http://127.0.0.1:8000/api/assets/$($asset.id)"
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/assets?kind=input' -Headers $aliceHeaders
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/assets?kind=input' -Headers $bobHeaders
```

第一条命令输出 `404`。再尝试使用 `kind=output` 上传：

```powershell
curl.exe -sS -o NUL -w '%{http_code}' -H 'Authorization: Bearer w6-alice-local-key' -F "file=@$imagePath" -F 'kind=output' http://127.0.0.1:8000/api/assets
```

预期 `422`。超限、伪造图片和清理重试由 W6 PostgreSQL 集成用例覆盖；SeaweedFS S3 故障场景另按 W4 adapter 验收。

### W6-03 删除、清理与孤儿扫描

删除后立即用 Alice 下载，应返回 `404`；重复删除返回 `204`。对象删除由 outbox/Worker 异步执行，若要验收真实队列清理，按 [W5 验收文档](w5-acceptance.md) 启动 Redis、Dispatcher 和 Worker：

```powershell
curl.exe -sS -o NUL -w '%{http_code}' -X DELETE -H 'Authorization: Bearer w6-alice-local-key' "http://127.0.0.1:8000/api/assets/$($asset.id)"
curl.exe -sS -o NUL -w '%{http_code}' -X DELETE -H 'Authorization: Bearer w6-alice-local-key' "http://127.0.0.1:8000/api/assets/$($asset.id)"
curl.exe -sS -o NUL -w '%{http_code}' -H 'Authorization: Bearer w6-alice-local-key' "http://127.0.0.1:8000/api/assets/$($asset.id)"
```

预期依次为 `204`、`204`、`404`。在调度清理前，元数据已标记删除且不会再被列表/下载接口返回；最终清理会把 tombstone 的文件名/hash 等敏感元数据清空。先用 preview 模式核对过期资产与孤儿对象：

```powershell
conda run --no-capture-output -n imggen-agent python -m app.maintenance expire-assets
conda run --no-capture-output -n imggen-agent python -m app.maintenance scan-orphans --grace-hours 24
```

两条命令只打印数量和截断 key hash，不打印对象 key。不要在首次验收时增加 `--apply`；实际清理重试由自动化用例验证。

### W6-04 任务输出资产

真实图像任务沿用 W5 任务 API。确认 `GET /api/tasks/{task_id}` 返回的 `result.output_images` 非空，再从输出摘要提取 W6 asset ID；Alice 经 `/api/assets/{asset_id}` 下载应成功，Bob 应得到 `404`。输出资产必须带与任务相同的 `task_id`；任务重复收敛时，相同 task/hash 不得重复创建 output asset。若暂不运行 GPU/ComfyUI，以 `W6_POSTGRES_INTEGRATION=1` 的自动用例验收服务层关联和幂等，不将其表述为真实图像任务验收。

### W6-05 记忆 owner、删除和索引投影

使用当前 Alice/Bob key 分别读取 `/api/memories`；结果只能包含对应用户记录。W6 PostgreSQL 实时用例创建临时 Alice 记忆，确认 Alice 可 query 命中、Bob 查询为空且 Bob 删除 Alice 的 ID 返回 `404`；Alice 删除返回 `204`，随后 PostgreSQL 查询和记忆检索均不可见。若部署启用 Qdrant，可在确认 `MEMORY_BACKEND=qdrant` 且 PostgreSQL URL 正确后，用下列命令从 PostgreSQL 重建投影：

```powershell
conda run --no-capture-output -n imggen-agent python -m app.rebuild_memory_projection
```

该命令会重写当前 Qdrant 记忆投影；首次 W6 验收不必运行，只有备份确认、环境与 collection 核对后再执行。

## 验收通过条件

- Alembic head 为 `42f19a8c6d31` 且 `alembic check` 无差异；W6 实时 PostgreSQL 用例通过。
- 自动化验证覆盖有效/非法/超限上传、私有读取、owner 404、输出资产 task 关联、记忆 owner/delete、软删除与清理重试。
- 人工 API 上传、hash 下载、Bob 隔离、删除后的立即隐藏和 preview-only 清理通过；使用 SeaweedFS 时另记录真实 bucket/服务版本和 S3 smoke 结果。
- 真实对象存储和 GPU 任务未运行时，清楚标注为未验收，不以 filesystem 或 mock 测试代替。
- 由用户确认 W6-01 至 W6-05 后，W6 才算整体验收完成；之后进入 W7。
