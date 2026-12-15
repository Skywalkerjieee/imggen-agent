# W0 Web 验收

用户于 2026-12-15 确认 W0-W7 阶段的基础 Web 流程已在本机验收通过。本文件仍记录 W0 当时的范围和自动化命令，测试输出属于阶段快照。

## 范围

W0 建立 React 页面外壳、工作区/任务/素材/记忆路由、统一 API 类型与本地 mock 数据、加载/空数据/错误状态，以及 Playwright Chromium 桌面和移动视口回归。此阶段不接入真实登录、FastAPI 或对象存储。

## 环境准备

- Windows 10/11，PowerShell。
- Node.js `26.13.1` 及 npm `11`（以 `web/package.json` 的 engines 为准）。
- 在 `D:\ImgGen\agent\web` 执行：

```powershell
npm install
npx playwright install chromium
```

## 自动验收

执行：

```powershell
npm run lint
npm run build
npm run test:e2e
```

预期：lint、TypeScript/Vite build 成功；Playwright 的 `desktop-chromium` 与 `mobile-chromium` 两个项目共 10 条用例全部通过。Playwright 自动启动 Vite，默认地址为 `http://127.0.0.1:4173`。

## 逐条用例

1. **工作区及主导航**：打开 `/`；确认应用外壳、`创作工作区`、`早上好，Alice`、`春季产品主视觉` 和 `Mock API` 可见；点击 `任务记录`；确认地址变为 `/sessions` 且任务列表含 `陶瓷杯场景探索`。
2. **素材与记忆路由**：打开 `/assets`；确认素材列表及 `spring-campaign.png`；点击 `长期记忆`；确认地址变为 `/memory` 且列表含 `品牌视觉偏好`。
3. **空态与错误态**：打开 `/assets?mock=empty`；确认显示 `素材库为空`；打开 `/assets?mock=error`；确认错误提示和 `重试` 控件可见；点击重试后仍显示可理解的错误状态，不出现未捕获异常。
4. **未知路由恢复**：打开 `/not-a-route`；确认 404 内容和 `返回工作区`；点击后回到 `/` 并加载工作区概览。
5. **移动端布局**：在 390×844 Chromium 视口打开 `/assets`；确认素材列表可见、页面没有横向溢出；点击 `长期记忆` 可到 `/memory`。

每条自动用例同时在 1440×900 桌面视口和 390×844 移动视口运行。失败截图保存在 `web/test-results/`。

## 手工浏览器验收

1. 在 `web` 目录运行 `npm run dev -- --host 127.0.0.1 --port 4173`，浏览器打开 `http://127.0.0.1:4173`。
2. 依次点击左侧 `任务记录`、`素材库`、`长期记忆`，确认标题、选中导航项和内容随路由同步。
3. 地址栏分别打开 `/assets?mock=empty` 与 `/assets?mock=error`，确认空态和错误态；错误态点击重试，确认页面保持可用。
4. 将视口缩至约 390×844，确认导航图标仍可操作、列表文字没有横向滚动或互相遮挡。

## 结果记录

验收通过条件：上述三条命令成功、10 条 Playwright 用例通过，并且手工步骤 1-4 均符合预期。真实 OIDC/API/资产上传链路不属于 W0 验收范围。
