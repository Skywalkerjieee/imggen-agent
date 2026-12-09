# ImgGen Agent Web

React + TypeScript + Vite 前端应用。Node 版本由仓库根目录的 `.node-version` 固定。

## 开发

```powershell
cd web
npm install
npm run dev
```

## 验证

```powershell
npm run lint
npm run build
npm run test:e2e
```

`npm run test:e2e` 使用 Playwright 在桌面与移动 Chromium 视口运行 mock 和 API 契约用例；首次执行前运行 `npx playwright install chromium`。W0/W1/W2/W7 验收细节见 `../docs/` 下对应阶段文档。

## 真实服务

启动 FastAPI 后，在 PowerShell 配置同源开发代理并运行 Vite：

```powershell
$env:VITE_API_MODE = 'real'
$env:VITE_AUTH_MODE = 'oidc'
$env:VITE_API_PROXY_TARGET = 'http://127.0.0.1:8000'
npm run dev -- --host 127.0.0.1 --port 4173
```

也可在本地开发时打开 `/?api=real&auth=oidc` 临时切换，不必改源文件。开发代理会转发 `/auth`、`/api` 和 SSE 请求；生产环境应由同源反向代理提供这些路径。完整真实联调前置条件和步骤见 [`../docs/w7-web-acceptance.md`](../docs/w7-web-acceptance.md)。

`src/main.tsx` 是 Vite 入口；应用级布局放在 `src/app/`，具体用户功能按需放在 `src/features/`，共享样式、API 客户端、组件和类型放在 `src/shared/`。默认使用 mock API；真实模式通过服务端 BFF Cookie 和 CSRF 保护接入业务 API，浏览器不保存长期 bearer token。
