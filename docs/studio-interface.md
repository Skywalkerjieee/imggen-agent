# 创作工作台 · 前端结构与演示验收

基于 W8 合并版本 `db7fd68`。本次更新仅涉及 Web 客户端和模拟数据，保持现有登录回跳、后端 API 和任务协议。

## 从哪里修改

| 入口 | 职责 |
| --- | --- |
| [App](../web/src/app/App.tsx) | 路由、身份状态、数据请求、任务订阅与跨页操作 |
| [WorkspaceHome](../web/src/app/WorkspaceHome.tsx) | 三栏布局、页面切换、会话文件与预览选择 |
| [CreativeWorkspaceSidebar](../web/src/app/CreativeWorkspaceSidebar.tsx) | 工作区树、标题查询、状态筛选及会话操作 |
| [Messages](../web/src/app/Messages.tsx) | 附件、流式消息、执行记录和任务各阶段展示。Markdown 渲染模块按需加载 |
| [WorkflowComposer](../web/src/app/WorkflowComposer.tsx) | 草稿、示例填入、参考图与计划确认 |
| [App.css](../web/src/app/App.css) | 按层叠顺序导入基础组件、列表、工作台、导航、设置、图库与工作台补充样式 |
| [LoginPage](../web/src/features/auth/LoginPage.tsx) | 登录和账号切换入口，回跳参数只用于导航 |

## 演示路径

在 `web/` 运行 `npm run dev`。未启用真实 API 和 OIDC 的环境可从 `/assets?mock=anonymous` 开始。登录后应回到素材库。模拟模式使用本地 SVG 样例，生成结果固定，页面会注明未调用模型。

1. 打开样图并下载，核对预览与下载内容。进入会话，点击“山湖插画”，检查已有草稿得到保留，未自动提交。
2. 生成计划，核对顶栏“待确认”和执行记录。确认后查看结果，展开已折叠的执行过程，再查看放大预览。
3. 在侧栏组合搜索和状态筛选。进入素材库、长期记忆、设置，检查页名、时间、深浅配色。管理页默认收起结果栏，仍可手动打开。
4. 在手机宽度切换两侧抽屉，核对输入、确认和返回操作。切换真实账号、生成真实图像和真实文件下载需在已配置的环境另行验证。

## 本机验证

2026-12-30，在 `web/` 执行 `npm run lint`、`npm run build`、`npm run test:e2e -- --workers=3`。Chromium 桌面和移动端共 84 项，82 通过，2 项为移动端跳过的桌面布局交互。浏览器用例使用 Mock 和拦截的 HTTP 响应。

W8 的主 JS 构建产物约 508 KB。本次约 351 KB，另有约 164 KB 的 Markdown 模块在首次显示消息时加载。两者均为构建输出大小，实际加载时间取决于网络与缓存。
