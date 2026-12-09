# Web 开发完整路线图

更新日期：2026-12-03  
状态：W0-W2 已验收；W2.1 UI 调整已完成；W3 实现与自动化测试已通过，等待真实 Keycloak 人工验收；W4 实现与后端自动回归已通过，等待真实存储人工验收；W5 实现、全量回归及 PostgreSQL/Redis 实时检查已通过，等待真实 ComfyUI 生成与用户验收；W6 已通过用户验收；W7 实现、lint/build 与 50 项浏览器测试已通过，等待真实服务人工验收

本文统一记录 Web 从 mock 原型到真实产品工作流的开发顺序、阶段退出条件和验收方法。Web 业务边界以 [P0 产品与数据方案](p0-product-data-plan.md) 为准，接口以 [P0 最小接口契约](p0-api-contract.md) 为准。各阶段仍按“完成实现、提供具体验收步骤、用户验收通过后再进入下一阶段”推进。

W7 后的详细 UI 调优与分阶段人工验收用例见 [Web 细节调优实施与验收计划](web-ui-refinement-plan.md)。

## 先回答：业务接入在哪一步

W2 是 mock API 驱动的前端流程验证，**不是**真实业务接入。HTTP API 模式的 Playwright 测试通过路由 mock 返回数据，只能验证前端请求路径、字段、CSRF 头和响应映射。

真实接入分三层：

1. **W3 接入真实登录身份**：Keycloak OIDC 与 FastAPI BFF 建立真实服务端 Cookie 会话；它打通的是身份，不是 Agent 业务流程。
2. **W5 开始接入真实业务后端**：PostgreSQL repository、真实会话/任务 API、持久任务队列和 Worker 接入 Agent/ComfyUI。这里是后端业务逻辑正式联通的起点。
3. **W7 完成 Web 真实业务接入**：Web 从 mock 切换至真实 BFF/API，连接会话、计划确认、任务进度和真实结果；真实参考图上传/下载依赖 W6 资产链路。

SeaweedFS 对象存储适配器可以在 W4/W5 并行准备，但真实图片上传和结果资产验收要等 W6。前端 API client 按已锁定的 P0 契约开发，可与后端并行；只有真实端到端验收依赖各服务实现完成。

## 阶段总览

| 阶段 | 范围 | 状态 |
| --- | --- | --- |
| W0 | Web 外壳、基础路由、mock 数据、状态页、Playwright 基础 | 已验收 |
| W1 | mock 登录边界、受保护路由、登录/退出、API client 形状 | 已验收；真实登录不在本阶段 |
| W2 | mock 创作任务闭环、计划/确认/取消/进度/结果、API 契约模拟 | 已验收 |
| W2.1 | W2 验收后按传统 Agent 三栏布局微调 UI，不改变业务逻辑 | 已按反馈完成迭代 |
| W3 | Web 真实接入 OIDC/BFF 会话 | 实现/自动化通过；待真实 Keycloak 人工验收 |
| W4 | 业务数据与资产存储基础接入：PostgreSQL repository、LangGraph checkpoint、SeaweedFS adapter | 实现/自动化通过；PostgreSQL live check 通过；待 SeaweedFS 与用户验收 |
| W5 | 真实 Agent 任务 API、Transactional Outbox、Celery/Redis Worker、任务进度与恢复 | 实现、自动回归、PostgreSQL/Redis 实时检查通过；等待真实 ComfyUI 生成及用户验收 |
| W6 | 私有资产及记忆生命周期：上传、下载、删除、owner 校验、保留与索引投影 | 用户验收通过 |
| W7 | Web 切换真实业务 API，完成真实图像创作纵向流程 | 实现与自动化通过（58 passed, 2 skipped）；待真实服务人工验收 |
| W8 | 安全、跨用户隔离、故障恢复、部署与产品级端到端验收 | 未开始 |

W0/W1/W2/W3 的当前范围和已有用例分别见 [W0 验收文档](w0-web-acceptance.md)、[W1 验收文档](w1-web-acceptance.md)、[W2 验收文档](w2-web-acceptance.md)、[W3 验收文档](w3-web-acceptance.md)。

## W0：Web 外壳与测试基线

**目标与交付**：建立 React + TypeScript + Vite 应用外壳、基础导航与路由、mock 数据、加载/空/错误状态、桌面和移动 Playwright 项目。

**状态**：已验收。真实登录、FastAPI、对象存储不属于 W0。

**验收步骤**：在 `web/` 执行 `npm run lint`、`npm run build`、`npm run test:e2e`；预期分别通过，Playwright 共 10 次通过（两个视口项目）。再按 W0 文档检查工作区、任务/素材/记忆路由、空态、错误态、404 恢复和 390px 移动布局。

## W1：mock 认证边界

**目标与交付**：实现匿名访问保护、登录入口、目标路由恢复、退出和登录失败状态；前端请求形状遵循 BFF 契约，不在 Web Storage 保存长期凭据。

**状态**：已验收。Keycloak realm/client、OIDC 回调、Cookie session 和 CSRF 服务端校验不属于 W1。

**验收步骤**：执行 `npm run lint`、`npm run build`、`npx playwright test tests/w1-auth.spec.ts` 和 `npm run test:e2e`；预期专项 10 次通过、全量 20 次通过。另按 W1 文档检查匿名访问跳转、登录后回跳、退出、模拟登录失败、`localStorage/sessionStorage` 为空及移动端布局。

## W2：mock 创作任务闭环

**目标与交付**：在认证边界内完成文生图/参考图编辑表单、会话和 mock 参考素材选择、确认开关、计划预览、确认/取消、模拟进度、结果预览/下载和错误恢复；锁定真实 API 的请求/响应映射。

**状态**：实现及自动化验收通过；按本轮约定，在用户完成人工验收前不进入 W2.1 UI 调整。

**自动验收步骤**：执行 `npm run lint`、`npm run build`、`npx playwright test tests/w2-workflow.spec.ts`、`npm run test:e2e`；预期 W2 专项 14 次、W0-W2 全量 34 次通过（桌面与移动视口）。

**人工验收步骤**：按 [W2 验收文档](w2-web-acceptance.md) 逐项检查 W2-01 至 W2-07：文生图计划确认和结果下载、取消后重开、关闭确认直接执行、参考图编辑必填校验、任务失败恢复、HTTP API mock 契约、320px 移动布局。下载结果必须明确标示为 mock 占位文件，不能误认为真实图像。

**退出条件**：用户确认上述人工流程符合预期。若发现问题，修复后重跑受影响用例及全量回归；验收通过后进入 W2.1。

## W2.1：按参考样式微调 UI

**目标与交付**：业务逻辑、API 字段和任务状态不变，将主工作区调整为传统 Agent 工作台：中间以对话/创作过程为主体，左侧可折叠历史会话/任务，右侧可折叠创作预览/文件下载；保留窄屏可用性。视觉细节按现有组件和参考图确定。

**依赖**：W2 人工验收通过。此阶段只改呈现与交互布局，不借机变更任务业务语义。

**自动验收步骤**：执行 `npm run lint`、`npm run build`、`npm run test:e2e`；W0-W2 已有行为用例全部继续通过。补充 Playwright 用例验证：左右栏分别可展开/收起；折叠后对话区获得可用宽度；会话选择和预览/下载行为不变；刷新/切换路由后的状态符合约定；桌面无重叠；320px/390px 窄屏下侧栏可访问且无横向溢出。

**人工验收步骤**：桌面检查三栏层级、对话区宽度、任务历史选择、右侧预览和下载；逐一折叠/展开两侧栏并完成一次 mock 任务。移动端检查侧栏打开/关闭路径、主输入区和操作按钮可用、内容不遮挡。

**退出条件**：既有 W2 业务用例无回归，新增布局用例通过，用户确认 UI 调整通过。

## W3：真实 OIDC 登录与 BFF 会话

**目标与交付**：准备 Keycloak 产品 realm/client 导入定义；FastAPI 实现 `/auth/login`、`/auth/callback`、`/auth/session`、`/auth/logout`；使用 Authorization Code + PKCE、服务端 session Cookie、CSRF token 和内部 `(issuer, subject) -> user_id` 映射。React 使用同源 BFF 会话，不持久化 bearer token。OIDC 模式只在 `AUTH_MODE=oidc` 下启用；本地 disabled/API key 模式和 W2 业务 mock 保持不变。

**当前状态**：实现完成；后端 OIDC 模拟提供方测试、前端 Playwright、迁移静态 SQL 均已通过。Keycloak realm 需要部署到本机环境并完成下面的人工验收；自动化 mock 不视作真实 OIDC 验收。详细步骤见 [W3 验收文档](w3-web-acceptance.md)。

**验收步骤**：

1. `npm run lint`、`npm run build`、`npm run test:e2e` 全部通过，mock 模式保留可运行。
2. 启动本地 Keycloak 和 FastAPI，使用 Alice 登录；验证登录回调校验 state/nonce、Cookie 为 HttpOnly 且属性符合本地环境约定，`/auth/session` 返回 Alice 的内部身份。
3. 刷新页面仍保持登录；退出后 Cookie/session 失效，再访问受保护路由必须重新登录。
4. 对无效/过期会话请求受保护 API 得到 `401`；缺失/错误 CSRF token 的写请求被拒绝；有效 CSRF token 可完成写操作。
5. 登录失败、禁用身份、state 不匹配和回调重复使用均不能建立登录态；浏览器 `localStorage/sessionStorage` 和 URL 不出现长期 token。

**退出条件**：按 W3 文档完成真实 Keycloak 与 BFF 登录、退出、会话恢复、过期和 CSRF 人工验收。此时只证明身份链路已接入，不代表创作业务已联通。

## W4：业务数据层与私有对象存储基础

**Implementation status (2026-11-27):** Complete and ready for user acceptance. See
`docs/w4-acceptance.md` for delivered scope and executable acceptance cases. Automated
backend regression: 236 passed, 6 skipped. The opt-in PostgreSQL repository integration
check passed against the migrated P0 database. SeaweedFS live acceptance remains
environment-dependent; W5 owns the real Agent task API/worker, and W6 owns asset
upload/download business endpoints.

**目标与交付**：按 P0 数据模型接入 PostgreSQL repository 与事务边界；验证 LangGraph PostgreSQL checkpointer 的兼容性并将新产品会话 checkpoint 绑定 owner/session；实施 SeaweedFS `weed mini` S3 adapter 的 put/head/get/delete/exists。PostgreSQL 是业务状态权威，bucket 私有，业务代码只依赖 adapter。

**依赖与并行**：依赖现有已验收 schema/迁移。此阶段可与 W3 分开开发；实现后端存储适配器时，前端仍可并行完善 W2.1 后的 API client。

**验收步骤**：

1. 对空测试库应用迁移并重复检查迁移状态；运行 repository 单元/集成测试，验证 session、message、task、asset、memory、outbox 的约束和事务回滚。
2. Alice 与 Bob 创建相同外部 session 标识，确认数据库查询与 checkpoint namespace 不交叉；Bob 读取 Alice 的 session/task/asset ID 时返回统一 `404`。
3. 对 SeaweedFS adapter 运行契约测试：上传、HEAD 元数据、读取字节、删除、重复删除、对象不存在和存储不可用；bucket 不公开，客户端不能指定 object key。
4. 模拟对象已写入但元数据事务失败，确认孤儿对象清理/告警行为符合设计；检查日志不泄漏凭据或图像字节。

**退出条件**：存储契约通过，owner 约束有效，已有开发数据和 Qdrant volume 不受影响。真实 Web 图片上传仍留给 W6/W7。

## W5：真实 Agent 业务 API 与持久任务执行

**实现状态（2026-12-01）：** 已实现 PostgreSQL 会话/任务 API、owner 过滤、cursor 分页、请求幂等、确认/取消状态机、Transactional Outbox、Celery Worker、SSE 事件与 ComfyUI 结果恢复；自动化回归 `242 passed, 16 skipped`，W5 PostgreSQL 实时用例 `11 passed`，Alembic schema check、Redis PING 和 Selector loop API 启动检查通过。真实 ComfyUI 生成及用户验收仍待执行。完整步骤见 [W5 验收文档](w5-acceptance.md)。

**目标与交付**：将已有 Agent 能力接入 `/api/sessions`、`/api/sessions/{id}/turns`、`/api/tasks/{id}`、confirm/cancel/events 等产品接口；通过 PostgreSQL 保存任务状态和事件，以 Transactional Outbox 投递 Celery/Redis Worker；Worker 调用现有 Agent/LangGraph 与 ComfyUI，提供幂等、取消、失败、进度和重启恢复语义。

**这是后端真实业务接入的起点**：从本阶段开始，任务不再由前端 mock 推演，而由真实 API、Agent 和持久任务状态驱动。

**验收步骤**：

1. 使用 API 集成测试创建会话并提交文生图任务；服务端从 Cookie 身份解析 owner，不接受客户端 `user_id`；任务依次记录合法状态，不允许未批准的确认任务提前执行。
2. 对需确认任务验证 `awaiting_confirmation` 时可批准/拒绝，其他状态确认返回 `409`；取消后不得误报完成或写入错误副作用。
3. 对同一幂等键重复提交和 Outbox 重投，确认只创建/执行一个逻辑任务；验证 Redis 队列不作为最终业务状态来源。
4. 模拟 API 与队列投递之间进程退出、Worker 重启、ComfyUI 错误/超时和执行失败；检查 PostgreSQL 中状态事件可追踪、失败不报告成功、重启后可恢复。ComfyUI 提交结果不明时不得盲目重复消耗 GPU。
5. 验证 `/api/tasks/{id}/events` SSE 的状态顺序、`Last-Event-ID` 重连和 owner 校验；跨用户访问任务与事件均返回 `404`。

**退出条件**：真实 Agent 任务后端具备持久状态和故障恢复测试。此时 Web 可开始联调 mock 替换，但图片资产流程尚未完整。

## W6：私有资产和记忆生命周期

**实现与验收状态（2026-12-02）**：已实现资产上传/列表/下载/删除、owner 校验、软删除与 outbox 清理重试；记忆以 PostgreSQL 为权威并提供 owner 过滤、删除和索引投影重建；Agent 输出可登记为关联 task 的 output asset。文件系统和 S3 adapter 均实现私有对象读写。用户已确认 W6 阶段验收通过；实际运行的自动化/live 检查与未覆盖环境专项见 [W6 验收文档](w6-acceptance.md)，SeaweedFS 真实服务专项保留为 W8 集成风险，不阻塞 W6 签收。

**目标与交付**：实现 `/api/assets` 上传、列表、读取/下载、删除；保存 PostgreSQL owner/对象 key/hash/type/size/保留期限和任务关联；图片字节通过 SeaweedFS 私有 bucket；记忆元数据以 PostgreSQL 为权威，Qdrant 仅作可重建投影，并强制 owner filter。

**验收步骤**：按 [W6 验收文档](w6-acceptance.md) 执行迁移检查、自动回归、Alice/Bob 资产/记忆隔离、上传和下载、删除与清理重试、输出资产关联及保留策略预览。默认本地文件系统验收不能替代 SeaweedFS live 验收。

**退出条件**：输入、输出资产和记忆的跨用户负向测试及删除一致性通过。

## W7：Web 切换真实 API 与完整创作流程

**目标与交付**：保留 W0-W2 mock 模式用于快速 UI 测试，同时增加真实环境配置；React API client 同源请求使用 `credentials: include`、CSRF token、统一错误 envelope 和 SSE；将会话、计划确认、任务进度、结果资产、上传/下载与真实 BFF 对接。

**当前实现状态（2026-12-03）**：已接入真实会话创建/历史恢复、真实资产和记忆映射、multipart 参考图上传、SSE 任务监听与 Last-Event-ID 续接、任务取消、真实结果图预览/下载、资产/记忆删除及 401 登录恢复；mock API 保持独立。侧栏明确区分“真实 API / BFF”与“OIDC 登录 / Mock 业务”。最新 `npm run lint` 返回 0（存在一条非阻断 effect warning）、`npm run build` 通过，全量 Playwright `58 passed, 2 skipped`。验收步骤和本地服务准备见 [W7 验收文档](w7-web-acceptance.md)。真实 Keycloak、PostgreSQL/对象存储、Worker 与 ComfyUI 的人工联调尚未由本阶段自动测试代替。

**验收步骤**：

1. 执行 `npm run lint`、`npm run build`、`npm run test:e2e` 及 W7 专项 Playwright，确保既有 mock 回归仍可独立运行，真实 API 响应映射符合 P0 契约。
2. 在本地真实服务配置中 Alice 登录，创建会话，提交文生图；确认计划后观察真实 task 状态/SSE 到完成，在右栏查看并下载真实结果。
3. 走参考图编辑链路：上传图片、选择新资产、提交编辑、确认后执行、查看和下载真实输出；验证刷新后会话/任务仍可恢复。
4. 测试任务取消、拒绝计划、API 401 会话失效、CSRF 403、网络断线重连、任务失败和重新开始；页面不得展示虚假的成功结果。
5. Playwright 真实后端测试通过专用环境变量显式启用，默认测试不依赖 GPU；真实生成验收单独标记并避免每次普通 CI 都消耗 GPU。

**退出条件**：真实登录后的浏览器可以完成文生图与参考图编辑主流程；mock 和 real 模式边界清楚，结果下载经过 API owner 校验。

## W8：产品级安全与发布验收

**目标与交付**：完成 P0 全链路验收、部署和运维边界，包括 Alice/Bob 隔离、任务重投/恢复、备份恢复、限流/审计、HTTPS 反代、私网依赖、保留/删除说明和可复现演示文档。

**验收步骤**：

1. 以 Alice、Bob 两个独立 Keycloak 用户完成浏览器全流程；跨用户 session、task、memory、输入/输出 asset ID 的读写均拒绝且不泄露资源存在性。
2. 运行后端全套 pytest/Ruff、前端 lint/build/mock Playwright；运行真实集成测试和已登记的 GPU smoke test，记录环境、结果与已知限制。
3. 执行 PostgreSQL/对象存储备份与隔离环境恢复；恢复后核对 owner、任务状态、资产可读性和记忆索引重建。
4. 注入 Worker 重启、Redis 暂不可用、SeaweedFS 暂不可用、ComfyUI 失败、过期 Cookie 和限流等故障；确认状态、错误提示、日志关联 ID 和恢复路径正确。
5. 按部署文档从干净环境启动单机 Compose；确认管理端口和模型服务未暴露公网，HTTPS/Cookie 配置和备份/保留说明可操作。

**退出条件**：满足 [P0 产品与数据方案](p0-product-data-plan.md) 的 P0 完成定义，并由用户按逐项清单验收通过。

## 执行约定

- 每阶段先完成实现和自动测试，再提供对应的人工步骤、预期结果和失败判定；收到用户验收通过后才推进下阶段。
- 真实 OIDC、真实 Agent 业务 API、真实上传/对象存储、真实图像结果分别标注，不能用 mock 测试替代。
- 接口实现以 [P0 最小接口契约](p0-api-contract.md) 为基准；若契约必须变化，先更新契约和测试，再改前后端。
- 所有资源 owner 从服务端认证主体解析。不能因 UI 隐藏、不可猜 ID 或向量过滤而省略后端授权测试。
- 保留当前开发数据、旧 SQLite checkpoint、Qdrant collection 与现有 assets；新 P0 数据与旧开发数据隔离，未获明确批准不迁移或清理。
- W3-W6 后端切片与 W2.1/W7 前端工作可以按稳定契约并行；W8 真实端到端验收必须等其依赖全部完成。
