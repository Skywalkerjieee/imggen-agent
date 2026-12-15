# W1 Web 认证与会话验收

用户于 2026-12-15 确认 W0-W7 阶段的基础 Web 流程已在本机验收通过。本文件记录 W1 mock 认证边界，不代表该阶段单独接入真实 Keycloak。

## 范围

W1 在 W0 页面外壳上加入认证边界：受保护路由的会话检查、匿名用户跳转登录、OIDC 登录入口、登录后恢复原路径、退出登录、登录失败提示、移动端账户操作，以及与 P0 BFF 契约一致的 API client 形状。

本阶段使用可控的本地 mock API 验收，不连接真实 Keycloak、FastAPI BFF、PostgreSQL 或对象存储。生产实现仍应使用同源 HttpOnly Cookie 会话，React 不保存长期 bearer token。

## 环境准备

- Windows 10/11、PowerShell
- Node.js `26.13.1`、npm `11`（以 `web/package.json` 的 `engines` 为准）
- 在 `D:\ImgGen\agent\web` 执行：

```powershell
npm install
npx playwright install chromium
```

## 自动验收

在 `D:\ImgGen\agent\web` 执行：

```powershell
npm run lint
npm run build
npx playwright test tests/w1-auth.spec.ts
npm run test:e2e
```

预期结果：

- `npm run lint` 成功退出。
- `npm run build` 成功完成 TypeScript 检查和 Vite 生产构建。
- W1 专项在 `desktop-chromium` 和 `mobile-chromium` 共运行 10 次，全部通过。
- 全量 W0 + W1 在两个 Chromium 项目共运行 20 次，全部通过。
- Playwright 未安装时先执行 `npx playwright install chromium`；测试配置会自动启动 Vite，默认地址为 `http://127.0.0.1:4173`。

## 逐条用例

### W1-AUTH-01 未登录访问受保护路由

1. 打开 `http://127.0.0.1:4173/assets?mock=anonymous`。
2. 确认地址变为 `/login?next=%2Fassets`。
3. 确认显示“登录工作台”和“使用 OIDC 登录”按钮。
4. 确认工作台壳体不存在，不能直接看到素材列表。

预期：匿名会话收到登录边界保护，原始目标路由通过 `next` 保留。

### W1-AUTH-02 登录后恢复目标路由

1. 从 `W1-AUTH-01` 的登录页点击“使用 OIDC 登录”。
2. 确认回到 `/assets`，并显示 `spring-campaign.png`。
3. 在浏览器控制台执行：

```js
({ local: localStorage.length, session: sessionStorage.length })
```

4. 确认结果为 `{ local: 0, session: 0 }`，地址栏没有 bearer token 或其他登录凭据。

预期：mock 登录只恢复会话状态；UI 不把长期凭据写入 Web Storage 或 URL。

### W1-AUTH-03 退出后不能继续访问，并可重新登录

1. 打开 `http://127.0.0.1:4173/`。
2. 点击账户区的退出图标。
3. 确认跳转到 `/login?next=%2F`，工作区内容消失。
4. 再点击“使用 OIDC 登录”。
5. 确认回到 `/` 并重新显示工作区概览。
6. 在 390×844 移动视口重复 1-5，确认账户区仍可操作且没有横向溢出。

预期：退出清理当前 mock 会话；后续受保护访问必须重新建立登录态。

### W1-AUTH-04 登录失败保持在认证边界

1. 打开 `http://127.0.0.1:4173/assets?mock=login-error`。
2. 点击“使用 OIDC 登录”。
3. 确认仍停留在 `/login?next=%2Fassets`。
4. 确认页面显示 `模拟 API 暂时不可用` 错误提示。
5. 确认工作台壳体和素材列表均未出现。

预期：身份提供方或登录接口失败时不会伪造成功登录，也不会绕过受保护路由。

### W1-AUTH-05 移动端登录布局

1. 使用 390×844 Chromium 视口打开 `http://127.0.0.1:4173/?mock=anonymous`。
2. 确认登录面板完整可见，按钮文字不截断。
3. 确认 `document.documentElement.scrollWidth <= document.documentElement.clientWidth`。

预期：登录页在移动端没有横向滚动，文本和主要操作不重叠。

## 手工浏览器验收

启动开发服务器：

```powershell
cd D:\ImgGen\agent\web
npm run dev -- --host 127.0.0.1 --port 4173
```

浏览器打开 `http://127.0.0.1:4173/`，依次检查：

1. 工作区正常显示 Alice 与 Mock API 状态。
2. 点击退出图标，进入登录页；点击 OIDC 登录后回到工作区。
3. 直接打开 `/assets?mock=anonymous`，确认先登录、再回到素材页。
4. 直接打开 `/assets?mock=login-error`，确认错误提示可读且不会进入素材页。
5. 将窗口缩到约 390px，确认导航、账户操作和登录页没有横向溢出。

## 当前结果

2026-11-25 本机结果：

- `npm run lint`：通过。
- `npm run build`：通过。
- `npx playwright test tests/w1-auth.spec.ts`：10 passed。
- `npm run test:e2e`：20 passed（W0 10 次 + W1 10 次，桌面和移动 Chromium）。

## 边界与后续

W1 只证明前端认证边界和 mock 流程。真实 Keycloak realm/client、`/auth/login` 回调、服务端 Cookie session、CSRF、会话过期、FastAPI BFF `401/403` 和真实用户隔离需要在后续 OIDC/BFF 集成阶段单独验收；本阶段通过的 mock 测试不能替代真实安全验收。
