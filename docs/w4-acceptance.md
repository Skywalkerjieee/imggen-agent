# W4 验收：PostgreSQL 与私有对象存储

更新日期：2026-11-27

本阶段记录的完整后端测试为 `236 passed, 6 skipped`，可选 PostgreSQL 实时集成测试为
`1 passed`；`alembic upgrade head` 已连续执行两次。该阶段的基础流程已由用户确认验收通过。
当时未执行 SeaweedFS/S3 live 测试，该部署和备份恢复仍需单独验证。

W4 只实现存储基础设施，不会将 Web 应用切换到真实任务 API。W5 负责真实 Agent 任务 API
和 Worker；W6 负责资产上传/下载业务接口；W7 负责将 Web 从 mock API 切换到这些真实接口。

## 已交付内容

- 为会话、消息、任务、任务事件、资产、记忆和 outbox 记录提供按 owner 隔离的
  PostgreSQL repository。
- 提供明确的 `DatabaseUnitOfWork` 事务边界：成功时提交，发生异常时回滚。Repository
  不会隐式提交事务。
- 可选启用 `CHECKPOINT_BACKEND=postgres`，使用 `langgraph-checkpoint-postgres`。
  原有的 `sqlite` 和 `memory` checkpoint 模式仍然可用。
- 对 checkpoint thread ID 按用户隔离。同一个外部 session ID 会为 Alice 和 Bob 生成
  不同的 LangGraph namespace。
- 提供 `ObjectStore` 接口和适用于 SeaweedFS `weed mini` 的 S3 兼容适配器。Bucket
  保持私有，对象 key 由服务生成，格式为 `assets/{asset_id}/content`。
- 对象上传成功但元数据提交失败时执行尽力而为的孤儿对象清理。清理日志只包含 key
  哈希和异常类型。

## 自动化验收

在 `D:\ImgGen\agent` 目录执行：

```powershell
$env:PYTHONIOENCODING = 'utf-8'
conda run --no-capture-output -n imggen-agent pytest tests/test_w4_storage.py tests/test_w4_repositories.py tests/test_w4_checkpoint.py -q
```

预期结果：`11 passed`。

运行之前的数据库、认证和安全回归测试：

```powershell
conda run --no-capture-output -n imggen-agent pytest tests/test_p0_database.py tests/test_oidc_auth.py tests/test_security.py -q
```

预期结果：全部测试通过。W4 实现不得改变现有 SQLite checkpoint、文件系统资产存储、
Qdrant、API key 或 OIDC 行为。

针对现有已迁移的 P0 数据库运行 PostgreSQL repository 实时集成测试。测试使用新的 UUID，
并且只删除本次测试产生的探测数据：

```powershell
$line = Get-Content .env.p0 | Where-Object { $_ -match '^P0_DATABASE_URL=' } | Select-Object -First 1
if (-not $line) { throw 'P0_DATABASE_URL is missing from .env.p0' }
$env:P0_DATABASE_URL = $line.Substring('P0_DATABASE_URL='.Length)
$env:W4_POSTGRES_INTEGRATION = '1'
conda run --no-capture-output -n imggen-agent pytest tests/test_w4_live_postgres.py -q
```

预期结果：`1 passed`。该测试验证 PostgreSQL 上真实的 owner 过滤查询、复合外键拒绝和
事务回滚。测试完成后取消设置 `W4_POSTGRES_INTEGRATION`。

只有在配置好批准使用的私有测试 bucket 后，才运行 S3 兼容存储实时测试：

```powershell
$env:OBJECT_STORE_BACKEND = 's3'
$env:OBJECT_STORE_ENDPOINT_URL = 'http://127.0.0.1:8333'
$env:OBJECT_STORE_BUCKET = 'imggen-assets'
$env:OBJECT_STORE_REGION = 'us-east-1'
$env:OBJECT_STORE_ACCESS_KEY_ID = '<test access key>'
$env:OBJECT_STORE_SECRET_ACCESS_KEY = '<test secret key>'
$env:W4_S3_INTEGRATION = '1'
conda run --no-capture-output -n imggen-agent pytest tests/test_w4_live_s3.py -q
```

预期结果：`1 passed`。测试会写入并删除一个名称唯一的探测对象。测试使用显式配置，
不会读取 `.env`。不要使用生产凭据或公开 bucket。完成后取消设置测试变量和对象存储变量。

运行完整后端测试套件：

```powershell
conda run --no-capture-output -n imggen-agent pytest -q
```

## 人工验收用例

### W4-01 数据库迁移与 PostgreSQL schema

1. 只启动现有的 P0 PostgreSQL 服务，不要删除数据卷。本项在 W4 实现期间已经执行过：
   `alembic upgrade head` 连续两次成功完成。
2. 将数据库 URL 加载到当前 PowerShell 进程中，但不要打印 URL：

```powershell
$line = Get-Content .env.p0 | Where-Object { $_ -match '^P0_DATABASE_URL=' } | Select-Object -First 1
if (-not $line) { throw 'P0_DATABASE_URL is missing from .env.p0' }
$env:P0_DATABASE_URL = $line.Substring('P0_DATABASE_URL='.Length)
conda run --no-capture-output -n imggen-agent alembic upgrade head
```

3. 再次执行 `alembic upgrade head`，必须具备幂等性。
4. 预期存在的表包括 `sessions`、`messages`、`tasks`、`task_events`、`assets`、
   `memories` 和 `outbox_events`。
5. 执行上面的 PostgreSQL 可选实时测试。该测试验证事务回滚后不残留记录，并验证 owner
   不匹配的子记录插入会被数据库复合外键约束拒绝。

### W4-02 按 owner 隔离的 repository 行为

1. 创建两个 UUID 用户 Alice 和 Bob，并在测试驱动中使用相同的外部 session 标识。
2. 通过 `SessionRepository`、`TaskRepository` 和 `AssetRepository` 在 Alice 名下创建记录。
3. 使用 Bob 的 repository 查询这些记录的 ID。
4. 预期结果：每个 `get_owned`、`list_owned`、状态更新、事件列表、删除和幂等查询都必须
   包含调用者的 `user_id`；Bob 只能得到 `None` 或空结果。
5. 尝试使用不匹配的 owner 关联消息、任务、任务事件或资产。预期 PostgreSQL 复合外键
   约束拒绝该事务。
6. 验证 API 层访问其他用户拥有的对象时仍返回 `404`。接口层行为由 W5/W6 完成，W4
   提供 repository 隔离边界。

### W4-03 PostgreSQL LangGraph checkpoint

1. 设置 `CHECKPOINT_BACKEND=postgres`，并确保启动 Uvicorn 的同一个进程中存在
   `P0_DATABASE_URL`。Windows 下 `psycopg` 异步模式不兼容 Uvicorn 默认使用的
   `ProactorEventLoop`，因此启动时要显式使用项目提供的 Selector loop factory。已验证安装的
   `AsyncPostgresSaver` API；应用真实重启后的持久化仍需要人工验收。
2. 启动后端：

```powershell
conda run --no-capture-output -n imggen-agent python -m uvicorn app.main:app --loop app.uvicorn_loop:selector_event_loop --port 8000
```

3. 确认服务启动完成，并确认 `AsyncPostgresSaver.setup()` 创建了 checkpoint 表。
4. 使用现有的认证 API 测试客户端，使用相同的外部 `session_id` 分别以 Alice 和 Bob
   发送两轮消息。
5. 预期结果：每个用户只能看到自己的 checkpoint 状态。重启后端并再次读取，PostgreSQL
   模式应保留重启前的状态。
6. 切回 `CHECKPOINT_BACKEND=sqlite`，确认原有命令行本地流程仍使用 SQLite 文件启动。
   本项测试期间不要删除该文件。

### W4-04 SeaweedFS/S3 适配器契约

1. 启动 SeaweedFS `weed mini` 或其他批准使用的 S3 兼容测试服务，并创建私有 bucket。
   实时往返测试需要显式启用；fake client 契约测试会在默认自动化测试中执行。
2. 在服务进程中设置以下变量（值为占位示例）：

```powershell
$env:OBJECT_STORE_BACKEND = 's3'
$env:OBJECT_STORE_ENDPOINT_URL = 'http://127.0.0.1:8333'
$env:OBJECT_STORE_BUCKET = 'imggen-assets'
$env:OBJECT_STORE_ACCESS_KEY_ID = 'change-me'
$env:OBJECT_STORE_SECRET_ACCESS_KEY = 'change-me'
```

3. 依次验证 `put`、`head`、`get`、`exists`、`delete` 和重复 `delete`。
4. 预期结果：字节内容、Content-Type、大小和 metadata 可以完整往返；重复删除成功；
   不存在对象的 `head`/`get` 映射为 not-found；服务不可用映射为 unavailable 错误。
5. 检查 S3 请求或 bucket policy。适配器不得发送 `ACL=public-read`，也不得暴露公开 URL
   或 presigned URL。浏览器输入不得直接作为 object key；服务代码统一生成
   `assets/{asset_id}/content`。

### W4-05 孤儿对象清理与日志安全

1. 让对象写入成功，并强制数据库元数据提交失败。
2. 预期结果：事务回滚，对象被删除，并将原始错误继续抛给调用方。
3. 让清理操作故意失败一次。预期输出一条包含短 key 哈希和异常类型的 warning；日志中
   不得出现凭据、对象字节或原始图片内容。
4. 为运维清理任务记录孤儿对象 key。自动资产生命周期和重试策略属于 W6 范围。

## 退出条件

- W4 自动化测试和现有后端回归测试全部通过。
- 已验证 PostgreSQL owner 约束和显式事务行为。
- PostgreSQL checkpoint 模式是可选的，且不会破坏 SQLite/memory 模式。
- 已验证 S3 适配器契约和失败清理行为，且不会暴露公开对象 URL。
- 现有开发数据、SQLite checkpoint、Qdrant collection 和文件系统资产保持不变。
- W5 可以开始真实任务 API、Transactional Outbox 和 Worker 集成。
