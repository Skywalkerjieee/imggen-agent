# ImgGen Agent

## 无 GPU 快速开始

在仓库根目录使用 Python 3.11+ 执行以下三行，即可启动本地 Agent API，
浏览 `http://127.0.0.1:8000/docs`。此模式以规则回退完成规划，
`DRY_RUN=true` 不向 ComfyUI 提交图像任务。

```powershell
python -m pip install -e ".[dev]"
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
$env:DRY_RUN = 'true'; $env:LLM_ENABLED = 'false'; python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 完整创作环境的外部依赖

- [ComfyUI](https://github.com/Comfy-Org/ComfyUI) 需单独安装在仓库外，默认由脚本从仓库同级的 `ComfyUI/` 启动，API 使用 `127.0.0.1:8188`。按其安装说明配置 Python 环境、节点及工作流所需模型。ComfyUI 遵循 GPL-3.0，本仓库通过 HTTP API 与其交互，不包含其代码和模型。
- [Ollama](https://ollama.com/download) 需单独安装，默认 API 为 `127.0.0.1:11434`；模型权重存放于仓库外的 `OllamaModels/`。也可以在设置中使用兼容 OpenAI API 的外部模型。
- 完整 Web 开发模式还需 Docker Desktop、PostgreSQL/Redis/Keycloak 容器、Node.js（版本见 `.node-version`）以及 `.[dev,p0]` 依赖。按照下文的环境模板和启动步骤配置。

默认目录不适用时，在执行 `start-dev.ps1` 之前设置 `IMGGEN_COMFYUI_ROOT`、
`IMGGEN_COMFY_PYTHON`、`IMGGEN_AGENT_PYTHON`、`IMGGEN_OLLAMA_MODELS`；
也可设置 `IMGGEN_CONDA_ROOT` 和 `IMGGEN_OUTPUT_DIR`。这些路径均指向仓库外。

这是一个围绕 ComfyUI 的本地优先图像生成/编辑 Agent 学习项目。当前已具备图像任务规划与执行、会话上下文、分层记忆和独立知识库 RAG 的基础闭环，并已实现第一阶段的用户身份隔离切片。该切片用于建立身份边界，不等同于完整的生产级多租户部署。

项目当前处于“第一阶段：整体框架搭建与可用性验证”。完整的功能范围、实现状态、验收标准和第二阶段边界见 [需求文档](docs/requirements.md)。

第一阶段的逐项核验结果记录在 [验收记录](docs/phase1-acceptance.md) 中。

第二阶段 P0 的产品与数据决策见 [P0 产品与数据方案](docs/p0-product-data-plan.md)，环境和依赖准备步骤见 [P0 技术栈准备清单](docs/p0-tech-stack.md)，Web/API/OIDC 边界见 [P0 最小接口契约](docs/p0-api-contract.md)。Web W0-W3 已实现并通过自动化测试；W2/W3 人工验收仍待完成。W3 接入的是 OIDC 身份与 BFF 会话，Agent 业务 API、对象存储、任务队列和真实图像创作仍未接入，也不代表第一阶段已验收完成。W3 步骤见 [验收文档](docs/w3-web-acceptance.md)。

## 当前实现状态

- Agent 以 LangGraph 编排，FastAPI 提供普通请求、流式计划确认、记忆和工具接口。
- 支持文生图 `text_to_image_z_image_turbo`、图像编辑 `image_edit_qwen_2509` 和 `image_edit_qwen_2511` 模板。2026-11-23 的本机验收确认文生图与 2509 可真实运行；2511 预检因缺少 `qwen_image_edit_2511_bf16.safetensors` 而阻断，安装对应模型前不属于当前可用工作流。
- 图像任务可经过意图识别、上下文检索、规划、确定性复核、用户确认、ComfyUI 预检与提交。参考图编辑可在提示词规划前调用视觉语言模型分析图像；生成后可进行图像分析，并在符合条件时自动尝试一次反思修订。
- 记忆分为会话工作记忆、语义偏好、情景任务和感知观察。工作记忆由 Checkpointer 管理；其他类型可由记忆存储后端持久化。偏好写入由意图识别授权，图像任务及分析结果可保存为情景或感知记录。
- 知识库与用户记忆使用独立存储配置。图像任务支持分类器控制的技术知识预取，并始终单独检索适用的提示词编写规范；显式 `knowledge.search` 使用注册工具路由。
- 每轮请求会生成统一诊断信息，记录 request/session ID、节点耗时、分类与 Planner 降级、检索来源和分数、工具耗时、失败阶段及可恢复警告；Terminal 的 `/inspect` 可以查看最近一次请求的诊断对象。
- 用户身份隔离已覆盖主体、checkpoint、记忆、图片和通用文件资产：`AUTH_MODE=disabled` 映射到配置的 `LOCAL_USER_ID`；`AUTH_MODE=api_key` 通过 Bearer key 映射可信 `user_id`。记忆读写删整理、确认/反馈、资产上传/下载、参考图读取和生成结果保存都按 owner 作用域执行。无 owner 的历史记忆默认不可见；`/health`、工作流列表等只读基础信息保持公开。
- 默认自动化测试使用模拟依赖，不需要 GPU。2026-11-23 的最新完整回归为 205 项通过、4 项真实依赖 smoke test 默认跳过；本机已实际验证文生图、Qwen 2509 编辑及多用户隔离链路，具体证据见 [阶段验收记录](docs/phase1-acceptance.md)。

图片资产只接受 PNG/JPEG/WEBP/GIF；通用文件以不透明字节流保存并强制作为附件下载，不会自动注入 Agent 或图像工作流。当前没有资产删除、配额、过期清理、API key 生命周期管理、速率限制或生产部署防护。ownerless Qdrant 记忆及操作者明确指定的旧图片/文件均有预览/确认迁移命令；旧 checkpoint 不自动迁移。基础隔离通过模拟测试和本机真实 API 验收，但仍不等同于生产级多租户安全加固。

## 当前边界

- Agent 编排：LangGraph
- HTTP 服务：FastAPI
- 本地 LLM：任意 OpenAI-compatible endpoint（Ollama/vLLM 都可以）
- 图像工具：ComfyUI `/prompt`、`/history`、`/view`
- 记忆：LangGraph Checkpointer 管理会话工作记忆，Qdrant 管理跨会话长期记忆
- 默认模式：`DRY_RUN=true`，不调用真实图像生成，方便先验证状态流转

## 启动开发环境

首次使用前，启动 Docker Desktop。若环境文件不存在，可从模板创建；在 `.env.p0` 中把 PostgreSQL、Redis、Keycloak 的模板密码换成本机密码，并保证 `P0_DATABASE_URL` 密码同步：

```powershell
Set-Location D:\ImgGen\agent
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path .env.p0)) { Copy-Item .env.p0.example .env.p0 }
notepad .env.p0
```

然后安装后端 P0 依赖及前端依赖：

```powershell
Set-Location D:\ImgGen\agent
conda run -n imggen-agent python -m pip install -e ".[dev,p0]"
Set-Location .\web
npm ci
```

之后每次启动或重启开发环境只需运行：

```powershell
Set-Location D:\ImgGen\agent
.\start-dev.ps1 -Wait
```

默认启动真实 Web 模式（OIDC + Agent API），并自动启动本机 PostgreSQL、Redis、Keycloak、Ollama、ComfyUI、Agent API、outbox dispatcher、Celery Worker 和 Vite；如果 `.env` 配置了本地 Qdrant，也会一并启动。脚本从 `.env`/`.env.p0` 读取配置，不打印数据库或服务密码；启动前会对本机 PostgreSQL 执行 `alembic upgrade head`，只应用待处理迁移，不清理数据库或 Docker 数据卷。`-Wait` 会等待 API、Web、Keycloak、PostgreSQL、Redis、Worker 和 dispatcher 就绪。

浏览器地址：`http://127.0.0.1:4173/?api=real&auth=oidc`。API 文档地址：`http://127.0.0.1:8000/docs`。各进程的日志显示在独立的 ImgGen PowerShell 服务窗口；重复运行命令会复用健康的服务并补启缺失项。需要让后端读取新的环境变量时，在对应服务窗口按 `Ctrl+C` 停止后再运行同一条启动命令。

终端 API-key 测试使用：

```powershell
Set-Location D:\ImgGen\agent
.\start-dev.ps1 -ApiKeyMode -Wait
.\chat.ps1 -Profile alice -ApiKey $aliceKey
```

`-ApiKeyMode` 会使用 `AUTH_MODE=api_key` 并启动 mock Web；终端 Agent 请求仍使用真实后端。API key 必须匹配服务端 `API_KEY_USERS` 映射。若基础设施由其他方式管理，可加 `-SkipP0Infrastructure`；若目标数据库已完成迁移或是远程数据库，可加 `-SkipMigrations`。停止 P0 容器时使用 `docker compose --env-file .env.p0 -f docker-compose.p0.yml stop postgres redis keycloak-db keycloak`，不要使用 `down -v`。

如果 PowerShell 阻止本地脚本执行，可以只对当前窗口放开：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

## 第一个请求

```json
{
  "message": "把这张图的背景改成雪山",
  "workflow": "image_edit_qwen_2509",
  "input_images": ["input/example.png"],
  "dry_run": true
}
```

`dry_run` 为 `true` 时，Agent 会完整执行意图识别、检索、规划、工具准备和记忆写入，但不会向 ComfyUI 提交任务。

## 会话状态与 Checkpointer

每个请求中的 `session_id` 会作为 LangGraph 的 `thread_id`。相同 `session_id` 的请求会恢复同一条会话状态；不传时会自动创建新的会话。

默认使用 SQLite Checkpointer，数据库保存在 `agent/data/agent_checkpoints.sqlite`。用户消息和 Agent 回复会累积为 `conversation_history`，本地 LLM 规划时会收到最近 8 条历史消息，用来理解“把它改成夜景”这类依赖上下文的追问。Agent 重启后，SQLite 中的会话仍可恢复。

开发或单元测试也可以设置 `CHECKPOINT_BACKEND=memory`；这种方式不写磁盘，进程重启后会丢失会话。

升级依赖后启动：

```powershell
python -m pip install -e ".[dev]"
```

要恢复某个会话，请在后续 `POST /agent/run` 请求中继续传入相同的 `session_id`。

### 记忆分层和写入规则

项目把记忆分成四类，但当前的落地边界不同：

- 工作记忆：LangGraph 的 `conversation_history` 和 SQLite Checkpointer，服务于当前会话，不写入 Qdrant。
- 语义记忆：用户明确表达的长期偏好，例如“我喜欢蓝调、低饱和风格”，默认重要度为 `0.9`。
- 情景记忆：一次具体的生成/编辑任务，例如某一张“黄昏山景海报”，默认重要度为 `0.5`。
- 感知记忆：图像分析成功后，可以保存生成结果的视觉质量观察；它与用户偏好分开存储和检索，不会被当作长期风格偏好。

当一条消息同时包含偏好和任务时，保存节点会拆成两条记录。例如“按照我喜欢的蓝调风格，生成一张黄昏山景海报”会保存“蓝调风格”为语义记忆，同时保存完整句子为情景记忆。规划节点也会将两类记忆分栏传给本地 LLM：语义记忆可以作为默认风格，情景记忆只用于用户明确引用上一张图或上一次任务的场景。 明确要求保存某种风格时，记忆提取会检查当前会话及同一用户最近的其他会话；找不到相关描述但用户明确点名一种风格时，已配置的 LLM 会先补充通用介绍，再将其作为长期记忆保存，并在回复中展示内容与来源。

`POST /agent/run` 响应中的 `retrieved_semantic_memories`、`retrieved_episodic_memories` 和 `retrieved_perceptual_memories` 可用于检查记忆分区；`retrieved_memories` 仍保留为兼容用途的合并列表。普通新任务只检索可复用的语义偏好；情景与感知记忆仅在明确延续当前会话任务时提供给规划器，避免相似历史任务污染新场景。

## 向量记忆与 Qdrant

启用 Qdrant 后，它用于保存语义偏好、情景任务和感知观察等长期记录；会话工作记忆仍由 Checkpointer 管理。项目通过 Ollama 的 `/api/embed` 接口生成向量，默认模型为 `nomic-embed-text`，并按余弦相似度检索。Agent 对语义偏好和历史任务采用不同的检索边界，不能把“向量相似”本身当作“可继承偏好”的依据。

先下载 embedding 模型（只需一次）：

```powershell
ollama pull nomic-embed-text
```

确认 Qdrant 已启动后，在 `.env` 中切换：

```env
MEMORY_BACKEND=qdrant
QDRANT_URL=http://127.0.0.1:6333
EMBEDDING_BASE_URL=http://127.0.0.1:11434
EMBEDDING_MODEL=nomic-embed-text
EMBEDDING_DIMENSION=768
```

`EMBEDDING_DIMENSION` 必须与 embedding 模型实际输出维度一致。第一次写入记忆时，Agent 会自动创建 Qdrant collection。Qdrant 中保存的是文本、记忆类型、元数据和时间戳，原始文本仍会返回给规划节点作为上下文。

## 知识库 RAG 与离线评估

`knowledge_base` 中的 Markdown 和文本文件使用独立知识库，不与用户长期记忆混存。Markdown 会按标题层级、自然段、列表和 fenced code block 进行结构感知分块；每个分块会保存标题路径、章节 ID、内容类型、字符数和估算 token 数。章节 ID 和分块 ID 是确定性的，因此修改一个章节不会让其他未变化章节全部重新生成 ID。

图像任务是否需要自动 RAG 由请求分类器的 `retrieve_knowledge` 字段决定。需要检索时，本地 LLM 可以生成最多三条独立技术查询；检索服务以原始相关分数为主，为多查询共同命中提供有限加成，并压制同一章节内高度重叠的分块。查询规划失败时会退回确定性的主查询，不阻断图像任务。用户明确请求的 `knowledge.search` 仍走独立工具路由，不会被自动检索开关关闭。API 响应中的 `knowledge_queries` 可用于检查本轮实际执行的查询。

仓库提供固定查询集和离线评估器：

```powershell
python -m app.knowledge.evaluation
```

默认读取 `tests/fixtures/knowledge_eval.json`。当前固定集包含 22 条查询，其中 17 条正例和 5 条负例，覆盖中英文及混合表述、工作流输入、故障排查、记忆边界、模型兼容性、工作流选择和提示词规范。评估器除命中率、`Recall@K`、MRR、nDCG 和上下文精确率外，还会输出负例拒答率、误检率、章节内近重复冗余率，以及按主题和语言分组的指标。2026-11-17 的词法后端基线为 hit rate 1.00、Recall@K 1.00、MRR 1.00、nDCG 1.00、context precision 0.77、负例拒答率 0.80、误检率 0.20、章节内近重复冗余率 0.00。

`tests/fixtures/knowledge_routing_eval.json` 另包含 7 条图流程路由用例，覆盖自动检索、显式 `knowledge.search` 和不应检索三种路径。直接检索评估回答“后端能否找到正确知识”，路由评估回答“Agent 在当前意图下是否应该检索”；用户偏好等记忆请求主要依靠路由层与知识库隔离，而不是要求底层检索器对所有相似措辞绝对拒答。路由用例由 `tests/test_knowledge.py` 执行。新增知识文档、修改分块策略、调整阈值或升级 Agentic RAG 后，应先运行离线评估，再运行完整 pytest，避免召回率提高但噪声同步增加。

## 运行诊断与故障降级

同步响应和流式最终结果都包含 `diagnostics`。该对象记录请求开始/完成时间、总耗时、各图节点耗时、当前或失败阶段、分类器与 Planner 的降级原因、知识检索查询及命中来源/章节/分数，以及工具执行摘要。SSE 的 `progress`、`plan` 和 `error` 事件也携带 `request_id` 与 `session_id`，便于把终端输出、API 事件和服务日志关联到同一轮请求。注册工具结果会附带 `duration_ms`。

自动记忆检索、自动技术 RAG 和提示词规范检索属于增强上下文：依赖暂时不可用时，Agent 会记录可恢复 warning，并在缺少该部分上下文的情况下继续。成功生成后的情景或感知记忆写入失败同样不会丢弃已经生成的图片；但用户明确要求写入长期偏好时，持久化失败会把请求标记为失败，避免回复“已记录”但实际未保存。

ComfyUI 工具明细把 `comfyui.submit` 与 `comfyui.result` 分开记录。前者成功只表示请求已经提交或排队，只有后者成功且解析出输出图片时，生成任务才会进入 `completed`。`/health` 在知识库启动索引失败时返回 `degraded`，不再始终报告完全健康。

## 真实依赖 smoke test

`tests/test_live_smoke.py` 默认全部跳过，不会仅因为运行普通 `pytest` 就访问本机服务。它包含以下独立检查：

- Ollama/OpenAI-compatible 接口能返回可解析的意图分类和中文结构化规划；
- Ollama embedding 与 Qdrant 能写入、检索并隔离临时记忆集合和知识集合；测试结束会删除随机命名的临时集合；
- ComfyUI 能针对文生图和 2509 图像编辑工作流执行 `/object_info` 预检；
- 真实文生图提交使用独立开关，默认不会排队生成任务。

在 PowerShell 中运行全部非生成 smoke test：

```powershell
$env:IMGGEN_LIVE_SMOKE = "1"
conda run -n imggen-agent pytest -q -m live_smoke
Remove-Item Env:IMGGEN_LIVE_SMOKE
```

也可以只检查单个服务，分别设置 `IMGGEN_LIVE_OLLAMA=1`、`IMGGEN_LIVE_QDRANT=1` 或 `IMGGEN_LIVE_COMFYUI=1`。这些测试读取现有 `.env` 中的服务地址、模型和集合维度配置。

只有在明确允许产生实际图片任务时，才运行真实提交测试：

```powershell
$env:IMGGEN_LIVE_COMFYUI = "1"
$env:IMGGEN_LIVE_COMFYUI_SUBMIT = "1"
conda run -n imggen-agent pytest -q -m live_smoke -k real_submission
Remove-Item Env:IMGGEN_LIVE_COMFYUI_SUBMIT
Remove-Item Env:IMGGEN_LIVE_COMFYUI
```

可用 `IMGGEN_LIVE_GENERATION_TIMEOUT_SECONDS` 单独调整真实生成等待时间。该提交测试固定使用 `text_to_image_z_image_turbo`，会在当前 ComfyUI 队列中产生一个真实任务。

2026-11-23 本机验证结果：Ollama 结构化分类/规划、Qdrant 临时记忆与知识集合、ComfyUI 文生图及 2509 编辑工作流预检共 3 项非生成 smoke test 通过；真实文生图 smoke test、Agent 文生图链路和 Agent 2509 参考图编辑链路均已生成实际输出。2511 因本机缺少对应 UNET 模型保持不可用状态。

## 接入真实 ComfyUI

1. 在 ComfyUI 中导出 **API format** 工作流 JSON。
2. 放到 `agent/workflows/`，文件名与请求中的 `workflow` 对应。当前已安装模型使用 `image_edit_qwen_2509.json`；只有安装 Qwen 2511 UNET 后才能使用 `image_edit_qwen_2511.json`。
3. 在 `.env` 中设置 `DRY_RUN=false`。
4. 确认 ComfyUI 在 `COMFYUI_BASE_URL` 运行。

### 工作流与模型预检查

真实提交前会读取 ComfyUI 的 `/object_info`，确认模板引用的节点类型、必需输入和模型/选项都可用；检查失败或 ComfyUI 无法提供节点信息时，任务会停止在提交前，并在响应的 `workflow_check` 中返回原因。检查结果缓存 30 秒。dry-run 不连接 ComfyUI，`workflow_check.status` 会是 `skipped`。

也可以单独检查：

```text
GET /tools/workflows
GET /tools/workflows/image_edit_qwen_2509/check?input_image_count=1
```

终端聊天中可用 `/workflows` 列出模板，再用 `/check-workflow` 检查当前默认工作流；`/check-workflow image_edit_qwen_2511` 可指定模板。检查按当前参考图数量验证可选输入节点，数量范围为 1 到 3。

### 统一工具调用与记忆工具

所有内置工具通过 `ToolRegistry` 注册，统一入口为：

```text
GET  /tools
POST /tools/invoke
```

调用体示例：

```json
{
  "name": "memory.search",
  "arguments": {
    "query": "蓝调 低饱和",
    "memory_type": "semantic",
    "limit": 10
  }
}
```

统一返回格式为 `tool`、`status`、`data`、`error`。当前已注册 `comfyui.list_workflows`、`comfyui.check_workflow`、`comfyui.submit`、`memory.search` 和 `memory.delete`；配置知识检索服务时还会注册 `knowledge.search`。记忆删除至少需要一个明确过滤条件；terminal 的 `/memory-delete <id>` 还要求输入 `DELETE` 确认。语义记忆整理通过单独的预览/确认接口执行，不允许 Planner 自主调用。

当前仓库中的蓝图文件是前端 blueprint 格式，不直接等同于 `/prompt` 所需的 API prompt graph；请从 ComfyUI 的 API format 导出后再放入这里。

## 规划复核与生成后反思

LLM 生成 `AgentPlan` 后，LangGraph 会在调用 ComfyUI 前运行确定性复核：校正意图、输入图片和用户显式 seed，清理提示词首尾空格，并阻止空白正向提示词或不可用工作流提交。`POST /agent/run` 的 `plan_review` 会返回 `passed`、`repaired` 或 `blocked`，以及修复项和问题列表。

规划复核不调用第二次 LLM，也不判断提示词的艺术质量；它关注输入一致性、工作流兼容性和执行约束。用户确认由请求级确认门统一管理，Planner 输出不能再触发第二次确认。若真实生成已完成且启用了视觉分析，Agent 可按分析结果进行一次反思修订。该闭环仍需扩展端到端故障场景测试。

## 用户身份隔离计划与状态

认证主体、用户命名空间 checkpoint、confirm/feedback 所有者校验，以及由服务器上下文承载用户身份的工具调用已实现。记忆读、写、删、整理现在贯穿 API、工具、Agent 和存储后端强制绑定 owner；Qdrant 的逻辑记忆 ID 与 owner 隔离，旧的 ownerless 记录不会进入用户检索或整理。认证默认仍为本地兼容模式；配置 `AUTH_MODE=api_key` 后，受保护的 `/agent/*`、`/memory*` 和 `/tools/invoke` 路由要求 Bearer API key。

身份隔离遵循以下原则：

- 用户身份只能来自服务器认证层，不能信任请求体、查询参数或 Planner 提供的 `user_id`。
- 外部 `session_id` 只是用户可见的会话标识，内部 checkpoint key 必须包含认证用户命名空间。
- 用户长期记忆默认拒绝无身份查询；公共知识库仍可保持全局共享。
- 普通用户只能操作自己的记忆、会话和文件；跨用户管理操作使用独立管理员权限和 schema。
- 保留本地单用户兼容模式，但兼容模式也映射到明确的 `local-user`，不再依赖 `user_id=None`。

### 目标认证模型

内部认证主体已实现：

```python
@dataclass(frozen=True)
class RequestPrincipal:
    user_id: str
    roles: frozenset[str]
    auth_mode: str
```

配置支持以下模式：

```text
AUTH_MODE=disabled   # 本地兼容模式，映射到 LOCAL_USER_ID
AUTH_MODE=api_key    # 第一轮多用户认证实现
LOCAL_USER_ID=local-user
```

`AUTH_MODE=api_key` 使用 `Authorization: Bearer <api-key>`。API key 到用户身份的映射由服务器环境配置管理，原始密钥不会写入响应、checkpoint 或日志。可在 `.env` 中配置 JSON 映射，例如 `API_KEY_USERS={"dev-key":"alice"}`；终端客户端可使用 `./chat.ps1 -Profile alice -ApiKey $aliceKey`。Web 的 `AUTH_MODE=oidc` 使用 Keycloak 与服务端 Cookie BFF；W3 尚需完成 [人工验收](docs/w3-web-acceptance.md)，它不改变终端 API key 认证，也不代表 Agent 业务 API 已接入。

### 实施阶段

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 1 | 认证主体与配置基础 | 已实现：disabled/api_key 两种模式 |
| 2 | 会话及 checkpoint 隔离 | 已实现：用户命名空间与 owner 校验 |
| 3 | 长期记忆全链路隔离 | 已实现 owner 过滤和命名空间 ID；`user_id`、`session_id`、`memory_type`、`kind`、`id` 五个 Qdrant keyword payload 索引已建立，ownerless 迁移命令已提供 |
| 4 | 工具和 API 隔离 | 基础已实现；角色管理/管理员路由待做 |
| 5 | 图片和通用文件资产隔离 | 已实现 owner 私有存储、上传/下载校验、ComfyUI 输出代理和旧资产导入 |
| 6 | 数据迁移、完整验收和文档 | 文生图、2509 编辑及多用户真实服务验收已通过；25 条 ownerless 记忆和旧 checkpoint 保留未迁移，旧 checkpoint owner 映射与生产级部署验收仍待决策 |

#### 1. 认证主体与配置

`app/security/` 集中定义 principal、API key 认证依赖和 checkpoint 命名空间。`/agent/*`、`/memory*` 和 `/tools/invoke` 从依赖中取得当前用户；api_key 模式下缺少或无效凭证返回 `401`。memory 请求模型不接受用于切换身份的 `user_id`；管理员跨用户操作尚未开放。

#### 2. 会话和 checkpoint 隔离

外部继续使用原始 `session_id`，内部使用认证用户和会话共同派生稳定 `thread_id`，例如：

```python
thread_id = checkpoint_thread_id(user_id, session_id)
```

`AgentState` 携带可信 `user_id`；`/agent/run`、`/agent/stream`、`/agent/confirm`、`/agent/feedback`、`_prepare_turn` 使用相同的命名空间规则，并再次校验 checkpoint 中的所有者。跨用户 confirm/feedback 按未找到处理，避免泄露其他用户会话是否存在。

#### 3. 长期记忆隔离

所有自动检索和写入都必须传递当前用户：

```python
memory.search(..., user_id=state["user_id"])
MemoryItem(..., user_id=state["user_id"])
memory.delete(..., user_id=principal.user_id)
```

该规则覆盖语义偏好、情景任务、感知观察、搜索、删除和语义记忆整理。语义记忆稳定 ID 必须包含用户身份，避免两个用户保存相同偏好时指向同一个 Qdrant point：

```python
stable_id(f"semantic:{user_id}:{canonical_preference}")
```

Qdrant 继续使用共享 collection，Agent 自动检索/写入、工具/API 搜索删除和 `organize_semantic_memories` 均按当前 `user_id` 过滤，语义记忆 ID 也包含 owner。记忆 collection 已建立 `user_id`、`session_id`、`memory_type`、`kind`、`id` 五个 keyword payload 索引；知识 collection 当前只做全局向量查询，没有 payload 过滤条件，因此不需要这些索引。`user_id=None` 的历史记忆不会自动归属，可用下文的显式迁移命令预览并归属。

#### 4. 工具和 API 隔离

工具注册表使用由服务器/Agent 状态构造的调用上下文：

```python
@dataclass(frozen=True)
class ToolInvocationContext:
    user_id: str
    request_id: str
    session_id: str
    roles: frozenset[str]
    auth_mode: str
```

`memory.search`、`memory.delete` 和 `/tools/invoke` 从该上下文取得用户身份；ComfyUI 提交也据此决定是否允许本机路径。Planner 不具备切换用户、删除其他用户数据或构造管理员上下文的能力。公共 `knowledge.search` 可继续使用全局知识库，不与用户私有记忆混合。

#### 5. 图片和文件资源隔离

参考图通过 `POST /assets` 上传，返回的资产引用可用于 `/agent/run` 或 `/agent/stream`；终端 `/image <path>` 会先上传，再把引用附加到当前任务。通用文件可通过 `POST /files?filename=<name>` 上传、通过 `GET /files/{asset_id}` 下载；文件下载固定使用 `application/octet-stream` 附件响应，不会作为图像输入自动进入 Agent。认证模式拒绝任意服务器本地路径和裸 ComfyUI 输出 URL：

```text
data/assets/<sha256(user_id)>/inputs/
data/assets/<sha256(user_id)>/outputs/
data/assets/<sha256(user_id)>/files/<asset_id>/
```

资产 ID 是随机 UUID；原始用户名不会写入目录名或公开引用。图片上传按内容签名接受 PNG/JPEG/WEBP/GIF；通用文件名只保存为净化后的下载元数据，磁盘文件本身使用不透明名称。默认单文件上限 20 MiB，可通过 `ASSET_ROOT_DIR`、`ASSET_MAX_BYTES` 调整。读取参考图、生成后复制输出、视觉分析、后续编辑及图片/文件下载均重新校验当前 owner；下载响应使用 `private, no-store` 和 `X-Content-Type-Options: nosniff`。本地 `AUTH_MODE=disabled` 保留直接使用本机路径的兼容能力。

该隔离只保护经过 Agent API 的访问。共享部署时必须将 ComfyUI 端口限制在可信网络内，因为 ComfyUI 自己的 `/view` 接口不使用 Agent 的 owner 校验。当前没有资产删除、配额或自动过期清理。

#### 6. 旧数据迁移

现有 `user_id=None` 记忆不能在安全模式下继续作为全局记录返回。迁移命令默认只预览；应用前应暂停 Agent、备份 Qdrant，并确认 collection 中所有 ownerless 记录都应归属于同一个指定用户：

```powershell
python -m app.migrations.assign_legacy_owner --user-id local-user --preview
python -m app.migrations.assign_legacy_owner --user-id local-user --apply --confirm-user-id local-user
```

旧图片和通用文件必须由操作者显式指定来源路径和 owner；预览不复制，应用时只复制、不删除原文件，并输出新资产引用：

```powershell
python -m app.migrations.import_legacy_assets --user-id local-user --file "D:\ImgGen\input\old.png" --preview
python -m app.migrations.import_legacy_assets --user-id local-user --file "D:\ImgGen\input\old.png" --apply --confirm-user-id local-user
python -m app.migrations.import_legacy_files --user-id local-user --file "D:\ImgGen\input\notes.txt" --preview
python -m app.migrations.import_legacy_files --user-id local-user --file "D:\ImgGen\input\notes.txt" --apply --confirm-user-id local-user
```

可重复 `--file` 指定多个旧文件；图片迁移还可用 `--bucket outputs` 导入旧生成结果。系统不会按文件名或 ComfyUI 历史猜测 owner。2026-11-23 对记忆 collection 的只读核验为 31 个 point，其中 25 个缺少 `user_id`；`assign_legacy_owner --preview` 也扫描到 25 条，未改写 payload。因无法确定共同 owner，不能直接批量归属。payload 索引通过独立、默认只预览的命令建立：

```powershell
python -m app.migrations.ensure_memory_indexes --preview
python -m app.migrations.ensure_memory_indexes --apply --collection imggen_agent_memory --confirm-collection imggen_agent_memory
```

旧 checkpoint 使用未命名空间化的 `thread_id`；当前 SQLite 只读检查到 1,927 条 checkpoint、9,736 条 writes、144 个 thread ID，其中 129 个不是 UUID 格式。新版本不自动读取它们；在不能可靠判定历史 owner 的情况下保留原数据，不做自动迁移。

### 隔离验收矩阵

以下矩阵中的存储/API 项已通过模拟测试；真实 Qdrant、ComfyUI 服务以及部署网络隔离仍需单独验收：

1. 用户 A 和 B 使用相同 `session_id` 时，会话历史和 checkpoint 互不影响。
2. 用户 A 无法确认、反馈或恢复用户 B 的任务。
3. 两个用户保存相同偏好时生成不同的 memory ID。
4. 自动语义、情景和感知记忆检索不会返回其他用户记录。
5. 用户 A 使用用户 B 的 memory ID 删除时不会删除任何记录。
6. `/memory/organize` 只扫描和整理当前用户数据。
7. Planner 或工具参数提供伪造 `user_id` 时被拒绝或覆盖。
8. `/tools/invoke` 不能绕过当前认证身份。
9. 安全模式下无凭证或错误凭证返回 `401`。
10. `AUTH_MODE=disabled` 仍可使用 `local-user` 运行现有本地流程。
11. `user_id=None` 的旧记录在安全模式下默认不可见。
12. 用户无法读取其他用户的输入图像、输出图像或通用文件，且不能提交对方资产引用或服务器路径。
13. SSE、诊断和 checkpoint 记录正确用户关联，但不保存认证密钥。

虽然会话、记忆、工具、图片和通用文件资产已有基础 owner 隔离，项目仍不能声明具备生产级远程多租户安全保证；仍需补充 API key 生命周期管理、配额/速率限制、资产保留策略、旧 checkpoint 迁移决策及部署网络防护。

## 已知限制

- 自动化测试以 mock 为主，不能证明本机 Ollama 模型、Qdrant collection、ComfyUI 节点和 GPU 工作流组合始终可用。
- RAG 离线集已扩展到 22 条直接检索用例和 7 条路由用例，但仍是围绕当前本地知识库的小型回归集；词法后端的负例误检率仍为 0.20，后续还需加入更多对抗性噪声、长文档和真实 Qdrant 向量检索评估。
- Planner、意图分类器和参考图视觉分析依赖本地模型输出；虽有确定性校验、请求级诊断和部分降级路径，仍缺少持久化结构化日志、指标聚合、自动重试/退避，以及真实服务长时间运行下的故障注入验证。
- 本地模式仍是单用户体验；api_key 模式提供基础请求身份映射和图片/文件资产隔离，但没有 API key 生命周期管理、速率限制、资产配额/过期清理或生产级部署保证。

## 目录

```text
app/
  api/            HTTP 请求/响应模型与路由
  assets.py       owner 作用域的图片与通用文件资产存储
  llm/            OpenAI-compatible 本地模型适配层
  migrations/     旧记忆、图片和通用文件的显式迁移命令
  memory/         短期/长期记忆接口和实现
  services/       LangGraph 状态图与任务规划
  tools/          ComfyUI 和其他工具封装
  config.py       环境配置
  main.py         FastAPI 入口
docs/             阶段需求、验收标准和后续产品化边界
tests/            验证 Agent 合约与身份隔离，不依赖 GPU
workflows/        ComfyUI API format 工作流
```

## 下一阶段计划

当前基础功能已超出最初的 MVP 阶段，后续按可靠性和验证优先推进：

1. **建立端到端验收矩阵（已完成模拟验收）**：已覆盖文生图、参考图编辑、纯提示词、普通问答、显式知识查询、偏好写入与跨会话读取、临时风格覆盖、同会话任务追问，以及确认/取消，并断言状态、工具调用、输出和记忆变化。
2. **验证真实依赖链路（核心生成路径已实机验证）**：本机已通过 Ollama 规划、Qdrant 检索、ComfyUI workflow preflight，并于 2026-11-23 完成 Agent 文生图和 Qwen 2509 参考图编辑的真实提交、结果轮询、输出资产隔离及视觉分析；Qwen 2511 因缺少模型权重未通过预检。
3. **扩充并改善 RAG 评估（已完成首轮）**：已建立 22 条直接检索用例和 7 条路由用例，覆盖多语言、多主题、显式/自动/禁用检索和负例；已补充双语检索摘要、同章节近重复抑制、受限多查询融合及按任务类型排列提示词规范。当前词法基线 context precision 为 0.77，章节内近重复冗余率为 0.00。
4. **补齐运行诊断（已完成首轮）**：已统一记录 request/session ID、节点耗时、Planner fallback 原因、检索查询与分数、工具耗时、失败阶段和可恢复 warning；已覆盖自动检索降级、辅助记忆写入降级、显式偏好写入失败及 ComfyUI 排队后执行失败，避免把未提交、未保存或最终失败的任务报告为成功。
5. **添加用户身份隔离（基础切片已实现并完成首轮实机验收）**：认证主体、checkpoint、confirm/feedback、工具身份、记忆与图片/文件资产均按 owner 隔离；真实 API 验收与 `scripts/test-multiuser-memory.ps1` 已验证偏好 ID、跨用户删除、身份伪造拒绝和无认证拒绝，另已验证跨用户 confirm/feedback、记忆及资产访问边界。Qdrant 记忆过滤索引已建立。25 条 ownerless 记忆和未命名空间化 checkpoint 保留未迁移；下一步处理历史 owner 决策、清理/配额策略和部署网络验收，目前不宣称具备生产级多租户安全边界。
6. **维护文档与验收基线**：每次新增功能或变更运行边界后同步更新本文、工作流说明和评估结果，区分“已实现”“已通过模拟测试”和“已通过真实服务验证”。

