# W7 Web 真实业务 API 接入验收

更新日期：2026-12-02
用户于 2026-12-15 确认 W0-W7 基础流程本机验收通过。`lint`、`build` 和 Playwright 数字保留为本阶段历史自动化快照，本次文档更新没有重跑这些检查。

## 验收范围

W7 将创作工作区从 mock 业务数据切换到同源真实 BFF/API，同时保留 mock 模式。覆盖真实会话创建和恢复、输入图上传、计划确认、SSE 任务状态、结果图片预览/下载、资产和记忆管理、401 会话失效处理。浏览器只使用 BFF Cookie；CSRF token 保存在内存并随写请求发送。

已完成的自动化用例位于 `web/tests/w7-real-api.spec.ts`，并更新了 `web/tests/w2-workflow.spec.ts` 的真实 API 响应契约样例。自动化通过 Playwright 路由模拟后端，不连接 GPU、Keycloak、PostgreSQL、Redis 或对象存储；因此它验证浏览器/API 契约，不代替真实服务验收。

## 自动化验收

在 `web/` 执行：

```powershell
npm run lint
npm run build
npx playwright test tests/w2-workflow.spec.ts tests/w7-real-api.spec.ts
npm run test:e2e
```

预期：lint/build 成功；W2 mock 工作流不回归；W7 的桌面与移动 Playwright 用例全部通过。W7 自动用例至少验证：

- 首次提交时创建会话，并使用 multipart 和内存 CSRF token 上传 PNG 参考图。
- 任务请求使用后端契约字段 `input_asset_ids`、`options.require_confirmation`；真实模式不在 UI 固定工作流，由 Agent 判定。
- 从 `/api/tasks/{id}/events` 接收 SSE，再读取权威任务状态，展示计划并确认执行。
- 任务完成后从 `/api/assets/{id}` 加载结果预览，并通过同一 owner 校验 API 下载文件名正确的结果。
- 通过真实取消端点取消任务，不显示成功结果；刷新/重选会话后恢复服务端消息。
- API 返回 401 时跳到 OIDC 登录，同时把真实模式和目标会话写入 `next`；不保存 bearer token 到 Web Storage。

## 本地真实服务准备

1. 启动 Docker Desktop，并确认 `.env.p0` 已配置本机 PostgreSQL/Redis/Keycloak 密码。前端依赖首次安装使用 `cd web; npm ci`，后端 P0 依赖使用 `conda run -n imggen-agent python -m pip install -e ".[dev,p0]"`。
2. 在项目根目录执行统一启动命令：

```powershell
Set-Location D:\ImgGen\agent
.\start-dev.ps1 -Wait
```

脚本会加载 `.env`/`.env.p0`，启动 PostgreSQL、Redis、Keycloak、Agent API、outbox dispatcher、Celery Worker、Vite 和原有 Ollama/ComfyUI 服务，并对本机 PostgreSQL 应用待处理迁移。真实 Web 模式同时设置 `VITE_API_MODE=real` 和 `VITE_AUTH_MODE=oidc`，开发代理把 `/auth` 和 `/api`（包括 SSE）转发到 FastAPI。资产默认使用本地文件系统；配置 S3 后端时需先单独启动相应对象存储服务。

3. 打开 `http://127.0.0.1:4173/?api=real&auth=oidc`，使用已配置的 Keycloak 用户登录。不要把 Keycloak 密码、Cookie 或 CSRF token 粘贴到验收记录中。若本机基础设施由其他方式管理，可使用 `-SkipP0Infrastructure`；目标数据库已迁移或是远程数据库时使用 `-SkipMigrations`。

## 人工测试用例

### W7-01 登录及工作区加载

1. 未登录时直接打开 `/`。
2. 使用 Alice 登录并回到创作工作区。
3. 检查左栏任务会话和素材数量来自真实 API；浏览器开发者工具中确认请求使用同源 Cookie，Application/Storage 内没有 bearer token。

预期：登录回到原路由；会话、资产、记忆加载完成；页面不显示示例会话或 Mock API 标签。

### W7-02 新建并恢复会话

1. 在空工作区输入一条普通对话/创作请求并提交，或点击左栏“新建任务”。
2. 检查 `POST /api/sessions` 和 `POST /api/sessions/{id}/turns`，确认请求没有 `user_id`/owner 字段。
3. 选择另一个会话，再选回刚创建的会话；刷新浏览器。

预期：会话归属由服务端身份确定；选中会话后显示服务端消息和最近任务，不依赖 React 内存中的 mock task。

### W7-03 上传参考图并提交编辑

1. 在创作输入区选择一张小于配置上限的 PNG/JPEG/WebP 图片。
2. 确认上传成功后显示文件名，再提交“保留主体并更换背景”等编辑请求。
3. 检查 `POST /api/assets` 为 multipart，`kind=input`；随后 turn 请求的 `input_asset_ids` 包含刚返回的资产 ID。

预期：浏览器不设置错误的 JSON Content-Type；请求携带 CSRF；UI 不接受客户端传入 owner/object key；Agent 自行决定工作流。

### W7-04 计划确认与 SSE 进度

1. 保持“提交前确认计划”开启并提交创作。
2. 检查计划内容来自任务 API；确认计划后观察任务阶段和进度变化。
3. 在 Network 中确认读取 `/api/tasks/{id}/events` 的 `text/event-stream`；需要重连时请求携带 `Last-Event-ID`。

预期：未确认时不执行生成；确认后显示进行中，完成/失败/取消状态与服务端一致。任务长于数秒时页面持续等待，不出现固定短轮询超时。

### W7-05 真实结果预览与下载

1. 等待 Agent/ComfyUI 任务成功。
2. 展开右侧结果栏，检查预览图由 `/api/assets/{id}` 加载。
3. 点击下载，检查文件名、图像可打开，并在服务端确认下载通过当前 owner 校验。

预期：真实模式不显示 MOCK IMAGE 或占位成功文案；下载失败显示错误，不报告成功。

### W7-06 取消任务

1. 提交一条需要确认的任务，在计划页点击取消；也可在执行中取消。
2. 检查 `POST /api/tasks/{id}/cancel` 的 CSRF 头及最终任务状态。

预期：UI 显示已取消，不出现结果图或成功状态；服务端若报告取消太晚/需要对账，UI 如实显示任务最终状态。

### W7-07 401、403 与服务中断

1. 让登录 Cookie 过期后触发一个受保护的 API 请求。
2. 单独提交缺失/错误 CSRF 的写请求，确认服务端返回 403；然后恢复正常登录页面再提交。
3. 任务监听期间短暂断开 FastAPI/网络后恢复，观察 SSE 续接或查询回退；另测一次任务失败。

预期：401 返回 OIDC 登录且保留原会话路由；403/任务错误清楚可见且不误报成功；网络恢复后任务继续读取服务端状态。不得在客户端循环重发任务创建请求。

## 失败判定

- 请求字段或响应映射与 `docs/p0-api-contract.md` 不符，或真实模式实际仍显示 mock 数据。
- 参考图没有通过私有资产 API 上传，写请求未携带 CSRF，或者客户端保存了 bearer token。
- 任务状态只依赖本地计时器、长任务被错误判超时、401 未回登录，或失败任务显示成功。
- 结果预览/下载绕过 `/api/assets/{id}` owner 校验，或下载内容/文件名与服务端响应不符。

## 当前边界

自动化覆盖使用契约 mock 的浏览器测试；它不是 Keycloak、PostgreSQL、SeaweedFS/S3、Redis/Celery Worker、ComfyUI 的实时集成结果。完成本文件的真实服务人工用例后，记录运行环境、真实任务 ID（可脱敏）和结果，再将路线图状态改为“W7 已验收”。跨用户系统验收仍属于 W8。
