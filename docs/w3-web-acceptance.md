# W3 验收：OIDC 登录与 BFF 会话

更新日期：2026-11-27  
用户于 2026-12-15 确认本机基础登录、退出和账户切换流程验收通过。下方自动化与配置记录保留为阶段快照。
范围：Keycloak Authorization Code + PKCE、FastAPI BFF Cookie 会话、CSRF、登录/退出。会话、任务、素材、记忆业务 API 仍为 W2 mock，本阶段不验收真实 Agent 业务。

## 验收前准备

1. 确认 Docker Desktop 和本地 P0 PostgreSQL/Keycloak 可运行。不要执行 `down -v` 或删除任何数据卷。
2. 确认 `.env.p0` 已存在且 `P0_DATABASE_URL` 指向本机 P0 PostgreSQL。不要把连接串、Keycloak 管理员密码或测试用户密码粘贴到聊天、命令行参数或截图中。
3. 重新应用迁移。以下方式只把数据库连接串放在当前 PowerShell 进程环境中，不打印其值：

```powershell
$line = Get-Content .env.p0 | Where-Object { $_ -match '^P0_DATABASE_URL=' } | Select-Object -First 1
if (-not $line) { throw 'P0_DATABASE_URL is missing from .env.p0' }
$env:P0_DATABASE_URL = $line.Substring('P0_DATABASE_URL='.Length)
conda run -n imggen-agent alembic upgrade head
```

4. Keycloak realm 配置在 [imggen-realm.json](../keycloak/import/imggen-realm.json)。如该配置尚未导入，启动或重建 Keycloak 服务以执行 realm import：

```powershell
docker compose --env-file .env.p0 -f docker-compose.p0.yml up -d keycloak-db keycloak
```

导入只会创建不存在的 `imggen` realm，不会覆盖已存在的 realm。若 realm 已存在，请在 Keycloak Admin Console 对照 JSON 手动核对 client 配置，不要删除现有 realm。创建一个临时验收用户并设置仅供本次测试的密码；导入文件不包含账户或密码。

5. 启动启用 OIDC 的 FastAPI。保持此 PowerShell 窗口运行：

```powershell
$env:AUTH_MODE = 'oidc'
$env:OIDC_ISSUER = 'http://127.0.0.1:8080/realms/imggen'
$env:OIDC_CLIENT_ID = 'imggen-web'
$env:OIDC_REDIRECT_URI = 'http://127.0.0.1:4173/auth/callback'
$env:WEB_BASE_URL = 'http://127.0.0.1:4173'
$env:OIDC_COOKIE_SECURE = 'false'
conda run --no-capture-output -n imggen-agent python -m uvicorn app.main:app --reload --port 8000
```

6. 在另一个 PowerShell 窗口启动 Web，并保持运行：

```powershell
Set-Location D:\ImgGen\agent\web
$env:VITE_AUTH_MODE = 'oidc'
npm run dev -- --host 127.0.0.1 --port 4173
```

## 人工用例

### W3-01 首次登录与目标路由恢复

1. 打开 `http://127.0.0.1:4173/assets`。
2. 页面应进入登录页，并在登录成功后返回素材库路由。
3. 点击登录，使用刚创建的临时 Keycloak 用户完成登录。
4. 预期：浏览器回到 `127.0.0.1:4173/assets`；页面展示 Alice/测试用户名；页面业务素材仍明确是 W2 mock。
5. 失败判定：回调报 `400/503`、Keycloak 报 `invalid_redirect_uri`、登录后返回错误路由或无法加载页面。

### W3-02 Cookie 与浏览器存储

1. 登录后在浏览器开发者工具的 Application/Storage 面板检查 Cookies。
2. 预期：`imggen_session` 为 HttpOnly、SameSite=Lax、Path=/；本地 HTTP 测试的 Secure 为 false。登录流程 Cookie 已清除。
3. 检查 Local Storage 和 Session Storage：允许有主题偏好 `imggen-theme`，不得出现 access token、refresh token、ID token、session bearer 或 CSRF token。
4. 检查地址栏与浏览器历史：不得包含 code、state、nonce 或任何 token。OIDC 回调短暂携带的 code/state 在处理后应跳转清除。

### W3-03 刷新与服务端会话

1. 登录后刷新页面，并在工作区、素材库、长期记忆之间切换。
2. 预期：保持登录且显示同一内部用户；Network 中 `GET /auth/session` 返回 `authenticated: true`、用户资料和 CSRF token。业务区仍为 W2 mock。
3. 不复制或分享会话 Cookie；验收截图需遮盖 Cookie、CSRF 值和个人邮箱。

### W3-04 CSRF 与未登录拒绝

1. 保持已登录，在开发者工具 Console 执行 `fetch('/auth/logout', { method: 'POST', credentials: 'include' })`，不传 `X-CSRF-Token`。
2. 预期：响应 `403`，页面仍保持登录。
3. 打开新无痕窗口访问 `http://127.0.0.1:8000/memory?query=test`。
4. 预期：受保护 API 返回 `401`，不得返回任何用户记忆内容。
5. 在已登录页面使用侧栏“退出登录”执行正常退出，预期 Network 中 `POST /auth/logout` 带 `X-CSRF-Token` 并返回 `204`。

### W3-05 退出、撤销与重新登录

1. 完成 W3-04 的正常退出。
2. 预期：页面回到登录页，`imggen_session` 被清除；重新请求 `/auth/session` 返回匿名状态。
3. 在同一已登录浏览器退出后访问 `/memory?query=test`，预期为 `401`。
4. 重新登录，预期可以建立新会话并正常恢复受保护页面。

### W3-06 独立身份映射

1. 用两个不同 Keycloak 测试用户分别登录，记录页面显示的内部用户 ID（不要记录 Cookie/token）。
2. 预期：两个账号得到不同内部 ID；服务端按 `(issuer, subject)` 映射。后端自动化测试另行验证相同 email 不会导致身份自动合并。
3. 退出第一个账号，再以第二个账号登录；预期身份切换，不复用前一个会话。

### W3-07 API key 与本地兼容边界

1. 停止 W3 专用 FastAPI 进程。
2. 按原有 `start-dev.ps1`/`.env` 设置分别用 `AUTH_MODE=disabled` 和已配置的 `AUTH_MODE=api_key` 启动 Agent，再运行原有终端 smoke test。
3. 预期：W3 没有改变本地 disabled、Bearer API key 和 `chat.ps1` 的认证语义；这只验证兼容边界，不替代 W3 的浏览器 OIDC 验收。

### W3-08 同一浏览器更换账号

1. 在已登录的 Alice 会话中点击侧栏“退出登录”，保留当前浏览器窗口，不清除 Keycloak Cookie。
2. 登录页应同时显示“使用 OIDC 登录”和“更换账号”。普通登录用于继续浏览器已有的身份提供方会话；“更换账号”用于要求身份提供方重新认证。
3. 点击“更换账号”，预期跳转到 Keycloak 登录页并显示账号输入界面。输入 Bob 的测试账号完成登录。
4. 预期：应用回到登录前的站内页面，侧栏显示 Bob；刷新页面后仍显示 Bob。Alice 和 Bob 的内部用户 ID 应不同。
5. 失败判定：点击后仍静默进入 Alice、没有出现账号输入界面、应用仍显示 Alice，或浏览器 Local Storage/Session Storage 出现 bearer token。

## 自动化与退出判定

自动化命令在 `D:\ImgGen\agent` 与 `web` 目录执行：

```powershell
conda run -n imggen-agent pytest tests/test_oidc_auth.py tests/test_security.py tests/test_p0_database.py -q
conda run -n imggen-agent ruff check app tests alembic
```

```powershell
Set-Location D:\ImgGen\agent\web
npm run lint
npm run build
npx playwright test tests/w3-oidc.spec.ts
npm run test:e2e
```

后端测试使用 SQLite 与模拟 OIDC/JWKS；Playwright 对 `/auth/*` 使用路由模拟。它们不代表本机 Keycloak、PostgreSQL 联调或图像业务 API 已完成。W3 只有在 W3-01 至 W3-08 人工检查通过后才算验收通过；之后才进入计划中的 W4/W5。真实会话/任务/上传/结果 API 属于 W5-W7。
