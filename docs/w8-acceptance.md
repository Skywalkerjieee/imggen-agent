# W8 · 测试与持续集成基线

2026-12-29 至 2026-12-30，基于 `70f9477`。本轮按 [Python 平台路线](python-platform-roadmap.md) 验收自动化基线。旧版 [Web 路线图](web-development-plan.md) 中的全链路发布条件仍需分阶段验证。

## 如何复查

[CI 配置](../.github/workflows/ci.yml) 将普通 Python 测试、临时 PostgreSQL 和浏览器检查隔离成三个作业。以下是 Windows 本机验证方式，远程作业使用 Ubuntu。

在仓库根目录执行普通检查。数据库集成开关和真实推理开关默认关闭。

```powershell
conda run -n imggen-agent python -m ruff check .
conda run -n imggen-agent python -m pytest -q -rs
```

数据库作业使用全新的 PostgreSQL 18 实例。仅在独立测试 shell 中将 `P0_DATABASE_URL` 指向空测试库，使用 `postgresql+psycopg` 驱动。测试会执行迁移、写入数据并创建 checkpoint 表。

```powershell
$env:W4_POSTGRES_INTEGRATION = '1'
$env:W5_POSTGRES_INTEGRATION = '1'
$env:W6_POSTGRES_INTEGRATION = '1'
$env:UI3_POSTGRES_INTEGRATION = '1'
conda run -n imggen-agent python -m alembic upgrade head
conda run -n imggen-agent python -m pytest -q -rs tests/test_w4_live_postgres.py tests/test_w5_live_postgres.py tests/test_w6_live_postgres.py tests/test_ui3_live_postgres.py
```

浏览器作业在 `web/` 下使用仓库指定的 Node.js 版本，首次运行安装依赖与 Chromium。

```powershell
npm ci
npx playwright install chromium
npm run lint
npm run build
npm run test:e2e -- --list
npm run test:e2e -- --workers=2
```

## 验收证据与限制

| 检查 | 本地结果 | 覆盖范围 |
| --- | --- | --- |
| Ruff 与默认 pytest | Ruff 通过，285 通过、19 跳过 | 其中 15 项数据库用例由独立作业执行。另 4 项涉及 Ollama、Qdrant 和 ComfyUI，未开启 |
| PostgreSQL 18 | 空库升级至 `91bc2d65e4a1`，再次升级无新增迁移。两轮各 15 项通过 | W4、W5、W6、UI3。包含重复确认、取消竞争、事件重放、恢复与资产归属 |
| 前端检查 | lint 和构建退出码为 0，Playwright 收集 6 个文件共 74 项 | 现有 React Effect 警告和约 508 kB 的主 JS 体积警告仍在 |
| Playwright Chromium | 72 通过、2 跳过 | 移动端跳过桌面侧栏拖动和任务树布局。滚动位置用例另在桌面和移动端各重复 4 次，8 次通过 |

### 基线变更

- [工作流测试](../web/tests/w2-workflow.spec.ts) 检查计划复核阶段完成且消息可见。模拟结果的预览和下载共用内嵌 SVG，测试验证图片可解码，预览期间没有请求真实资产接口。
- 浅色主题恢复记忆行背景和记忆、设置标题的配色。滚动测试固定占位元素的高度，确认用户已退出自动跟随后再验证滚动位置。
- 数据库迁移测试读取 Alembic 当前 head 并保留必需列检查。重复确认与取消发生竞争时，若取消先取得锁，确认须返回明确的 409 冲突。两种顺序都只能产生一条恢复命令。

### 双用户验证

- [W5](../tests/test_w5_live_postgres.py) 使用两个 API key 身份和真实 PostgreSQL。两人均可读取自己的会话与终态事件，携带 `Last-Event-ID` 重连时仅返回后续事件。读取对方会话、任务、事件流或复用对方游标均返回 404。
- [W6](../tests/test_w6_live_postgres.py) 验证输入与输出资产的归属、长期记忆过滤和删除权限。对象存储使用内存替身。
- [W7](../web/tests/w7-real-api.spec.ts) 在同一浏览器上下文中退出并切换用户，核对侧栏、历史消息、资产列表和记忆。OIDC 与业务 HTTP 响应由 Playwright 模拟。

### 后续验收

Qdrant 客户端提示无法确认服务版本。真实 Keycloak 双账户、真实对象存储、GPU 任务以及服务中断和备份恢复，需要单独记录运行环境与结果。远程 CI 以 PR 对应的工作流运行记录为准。
