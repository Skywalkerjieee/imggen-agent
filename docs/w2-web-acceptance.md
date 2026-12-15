# W2 Web 创作任务闭环验收

用户于 2026-12-15 确认 W0-W7 阶段的基础 Web 流程已在本机验收通过。本文件中的 mock API 范围和测试输出仍是 W2 的历史记录。

## 范围

W2 在 W0 页面和 W1 mock 登录边界上，加入创作任务的浏览器工作流：输入提示词、选择文生图或参考图编辑、选择会话和参考素材、查看并确认计划或跳过确认、取消任务、查看进度、展示结果、下载结果占位文件，以及任务 API 错误提示。HTTP API 模式的请求路径、请求体、CSRF 头和任务/下载响应映射由路由 mock 进行契约回归。

默认验收使用本地 mock API。模拟任务不会调用 Agent、ComfyUI 或模型；下载的是注明 mock 的 SVG 占位文件。真实 Keycloak/BFF、Agent 业务 API、图片上传、持久任务队列、SSE 进度和真实图片结果尚未接入。HTTP API 自动用例由 Playwright 路由返回测试数据，不代表真实服务端验收通过。

## 环境准备

- Windows 10/11、PowerShell。
- Node.js `26.13.1`、npm `11`，以 `web/package.json` 的 engines 为准。
- 在 `D:\ImgGen\agent\web` 执行：

```powershell
npm install
npx playwright install chromium
```

## 自动验收

```powershell
npm run lint
npm run build
npx playwright test tests/w2-workflow.spec.ts
npm run test:e2e
```

预期：lint 和 build 成功；W2 专项在桌面 Chromium、移动 Chromium 两个项目各执行 7 条，共 14 条通过；完整套件包含 W0/W1/W2，共 34 条通过。Playwright 会自动启动 Vite，默认地址为 `http://127.0.0.1:4173`。如该端口被其他进程占用，先停止占用进程或调整 `web/playwright.config.ts` 的本地测试端口。

## 手工验收

启动开发服务器：

```powershell
cd D:\ImgGen\agent\web
npm run dev -- --host 127.0.0.1 --port 4173
```

在浏览器访问 `http://127.0.0.1:4173`。以下步骤使用默认 mock 数据，不需要后端服务或模型。

### W2-01 文生图计划、确认、进度和下载

1. 确认工作区显示“创作指令”“保存到会话”“工作流”和“提交前确认计划”。
2. 在提示词框输入“生成一张自然光下的春日陶瓷杯主视觉”，保留默认会话、`文生图 · Z Image Turbo` 和确认开关。
3. 点击“生成计划”。
4. 确认出现计划面板，包含刚才的提示词、当前会话/长期记忆读取步骤、文生图参数步骤，以及“取消任务”和“确认并开始”操作；此时不得显示完成结果。
5. 点击“确认并开始”。确认按钮和输入控件不应允许重复提交；观察状态从排队/生成中更新到完成，进度最终为 100%。
6. 确认结果区域显示 `imggen-result-mock.svg` 和 Mock 预览标识。
7. 点击“下载”，确认浏览器下载文件名为 `imggen-result-mock.svg`，页面提示这是 mock 占位文件而非真实生成图片。

通过条件：计划确认后才进入执行；任务最终显示成功；下载行为可触发且 mock/真实能力边界明确。

### W2-02 取消计划并重新开始

1. 在工作区提交一条新的默认文生图提示词。
2. 在计划面板点击“取消任务”。
3. 确认显示“任务已取消”，不显示结果和下载按钮。
4. 点击“新建任务”。
5. 确认取消状态消失、原提示词保留且可修改，提交按钮重新可用。

通过条件：取消后不再显示该任务的成功结果；可从终态开始新任务。

### W2-03 关闭确认后直接执行

1. 确认计划开关处于勾选状态时，点击开关取消勾选。
2. 输入提示词并点击“生成计划”。
3. 确认不出现计划确认面板，任务直接进入处理状态并最终显示结果。

通过条件：前端按 `require_confirmation: false` 提交，不要求二次确认。

### W2-04 参考图编辑与必填校验

1. 将工作流切换为“参考图编辑 · Qwen 2509”。
2. 确认出现“参考素材”选择框；未选择素材时“生成计划”保持禁用。
3. 选择 `ceramic-reference.jpg`，输入“保留杯子形状，将背景改成浅绿色春日庭院”。
4. 提交计划，确认计划中出现参考图编辑参数步骤，且提示词正确。
5. 取消该计划，避免与其他用例状态混淆。

通过条件：没有参考素材时不能提交；选择素材后可以预览对应编辑计划。当前素材来自 mock 列表，并未上传或发送图片字节。

### W2-05 任务 API 失败与恢复

1. 新开标签页访问 `http://127.0.0.1:4173/?mock=task-error`。
2. 提交一条有效提示词。
3. 确认页面显示“任务暂时无法继续”错误和可读的 API 失败原因，不显示成功结果。
4. 点击“重新开始”。
5. 确认错误面板关闭，提示词和表单仍可编辑。

通过条件：失败不会误报成功，错误不会破坏页面布局或阻止用户调整表单。该 URL 的模拟 API 会持续失败；要再次成功演示，请返回不带 `mock=task-error` 的默认地址。

### W2-06 HTTP API 契约模拟

该流程由自动化用例执行，因为 `?api=real` 要求本地有真实 BFF。不要把路由 mock 当作真实接口验收。运行 `npx playwright test tests/w2-workflow.spec.ts -g "HTTP API mode"`，确认用例验证：

- `POST /api/sessions/{session_id}/turns` 的 body 包含 `message`、`image_edit_qwen_2509`、`input_asset_ids` 和 `options.require_confirmation`。
- 创建任务与确认任务的 POST 都携带从 `/auth/session` 读取的 `X-CSRF-Token`。
- `POST /api/tasks/{task_id}/confirm` 发送 `{"approved":true}`。
- task envelope、snake_case 会话字段、任务结果和下载 `Content-Disposition` 文件名被正确处理。

通过条件：该模拟契约用例在桌面、移动两个 Playwright 项目均通过；真实后端联调仍需另行验收。

### W2-07 移动端布局

1. 在 Chromium DevTools 中将视口设置为 `320 × 740`。
2. 进入默认工作区，切换到 Qwen 2509 编辑，选择参考素材并提交长提示词。
3. 检查计划文本、取消/确认按钮和表单控件均可见、可操作。
4. 检查页面没有横向滚动条，按钮和文字不相互遮挡。

通过条件：内容宽度不超过视口，计划和操作无需横向滚动即可使用。

## 本阶段未验收项

- Keycloak 真实登录、BFF Cookie/CSRF 与跨用户授权。
- 真实会话、Agent 计划生成和工作流执行。
- 图片文件上传、后端资产 owner 校验和对象存储。
- SSE/持久化任务进度、取消竞态与服务重启恢复。
- 真实生成结果预览、下载及 Alice/Bob 数据隔离。
