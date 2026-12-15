# 第一阶段验收记录

本文更新于 2026-12-15。

这是历史核验记录，命令输出和测试数据对应 2026-11-23 的阶段快照。用户于 2026-12-15 确认 W0-W7 基础 Web 流程本机验收通过，该确认不补充本文件未记录的故障注入或发布验收。

本文记录第一阶段收尾核验的实际结果。每项只按当时记录的命令输出、自动化测试或真实服务证据标注。

## 1. 基线冻结

| 核验项 | 状态 | 结果 |
| --- | --- | --- |
| Python 与核心依赖版本 | 通过 | Python 3.12.15；FastAPI 0.143.2；LangGraph 1.2.15；Qdrant Client 1.19.1；pytest 8.4.2。 |
| PowerShell 启动脚本语法 | 通过 | `start-dev.ps1` 与 `chat.ps1` 均为 0 个语法错误。 |
| 自动化回归 | 通过 | 2026-11-23 快照为 `205 passed, 4 skipped`，耗时 5.51 秒。 |
| 真实非生成 smoke test | 通过 | `3 passed, 1 skipped`，覆盖 Ollama、Qdrant 与 ComfyUI workflow preflight；该次 smoke run 跳过生成提交，独立真实文生图和编辑提交见第 3 节。 |
| Agent API 健康状态 | 通过 | `/health` 返回 `ok`，知识库 `ready`，已索引 17 个分块。 |
| Ollama | 通过 | 服务可访问；发现 `qwen3:8b`、`qwen2.5vl:7b`、`nomic-embed-text:latest`。 |
| Qdrant | 通过 | 服务可访问；存在 `imggen_agent_memory` 和 `imggen_agent_knowledge`。 |
| ComfyUI | 通过 | 服务可访问；核验时运行队列与等待队列均为空。 |
| `.env.example` 配置覆盖 | 通过 | 39 个 Settings 字段中，38 个为活动示例；`API_KEY_USERS` 作为安全模式下的可选注释示例存在。 |
| 工作流版本基线 | 通过 | 已记录三个工作流文件的 SHA-256，见下表。 |
| Git 发布标签 | 历史状态 | 本文建立时仓库尚未纳入 Git，使用本文和文件哈希建立了当时的文件基线；仓库目前由 Git 管理。 |

### 1.1 工作流哈希

| 工作流 | SHA-256 |
| --- | --- |
| `image_edit_qwen_2509.json` | `3CE468AA1250872A2432E3EE56189203EAA7AA22F3FE88CA2024CD4BEEEC0C87` |
| `image_edit_qwen_2511.json` | `2BD53512E695AE321D152925ABD9B4E6DADC33BE4E5BC128F33B7AD0BA3F307E` |
| `text_to_image_z_image_turbo.json` | `CB5DF0C8A9830A661D576132C0D48771124F7B1AE907BDE731741DCBB47F44AF` |

## 2. 路由与上下文稳定性

状态：通过自动化核验。

| 核验项 | 状态 | 结果 |
| --- | --- | --- |
| 普通对话安全 fallback | 通过 | “刚才的临时校验词是什么”即使存在上一图像计划，也保持 `general_chat`，不调用 ComfyUI。 |
| 图像追问继承 | 通过 | 只有上一计划属于图像意图，且当前消息同时包含图像对象和修改动作时，才继承图像任务意图。 |
| 普通对话 revision context | 通过 | `_prepare_turn` 不再为普通对话计划构造图像修订上下文。 |
| 分类器历史窗口 | 通过 | Agent 图入口统一限制最近 6 条消息，诊断记录 available/injected 数量。 |
| Planner 历史窗口 | 通过 | Agent 图入口统一限制最近 8 条消息，诊断记录 available/injected 数量。 |
| 长会话回归 | 通过 | 8 轮、16 条累计消息下，分类器只收到最后 6 条，Planner 只收到最后 8 条。 |
| SQLite 会话恢复 | 通过 | 现有回归覆盖关闭并重新打开 Checkpointer 后恢复同一会话历史。 |

路由、上下文与迁移辅助测试均有回归覆盖；当前完整回归 `205 passed, 4 skipped`。

## 3. 真实图像链路

状态：通过当前支持工作流的真实核验。

| 核验项 | 状态 | 结果 |
| --- | --- | --- |
| ComfyUI 直接真实提交 | 通过 | `text_to_image_z_image_turbo` 真实 smoke test 生成输出，`1 passed`，耗时 112.66 秒。 |
| Agent 文生图计划与确认 | 通过 | `/agent/stream` 进入 `awaiting_confirmation`；批准后恢复同一 checkpoint 并执行。 |
| Agent 文生图执行 | 通过 | 意图 `text_to_image`，工作流 `text_to_image_z_image_turbo`，复核 `passed`，submit/result 均成功。 |
| 文生图输出与分析 | 通过 | 最终状态 `completed`，输出 1 个 owner 资产，生成后视觉分析 `completed`，资产下载返回 200。 |
| 参考图上传与分析 | 通过 | 测试图上传为 owner 资产；生成前分析 `completed`，已分析 1 张图片。 |
| 2509 图像编辑 | 通过 | 意图 `image_edit`，工作流 `image_edit_qwen_2509`，复核 `repaired` 后成功提交并取得 1 个输出。 |
| 编辑输出与分析 | 通过 | submit/result 均成功，最终状态 `completed`，输出视觉分析 `completed`，资产下载返回 200。 |
| 用户取消 | 通过 | 拒绝确认后状态 `cancelled`；0 次工具调用、0 个输出、ComfyUI 队列无变化、同 session 长期记忆为 0。 |
| 成功状态约束 | 通过 | 两条真实 Agent 链路只有在 `comfyui.result=success` 且存在输出资产后才返回 `completed`。 |
| Qwen 2511 工作流 | 当前不支持 | 预检 `blocked`：本机缺少 `qwen_image_edit_2511_bf16.safetensors`；当前支持边界明确为文生图和 2509 编辑。 |

真实核验产生的输出已复制到认证用户私有的 `/assets/outputs/{asset_id}`，未直接向客户端暴露 ComfyUI `/view` URL。

## 4. 多用户真实验收

状态：通过真实 API 和本机服务首轮验收；用户对话上下文的模型回答仍有偶发分类/表述不稳定，记录为观察项，不视作数据边界通过证据。

| 核验项 | 状态 | 结果 |
| --- | --- | --- |
| 同 session 偏好隔离 | 通过 | Alice、Bob 使用相同 session 和相同偏好文本各自写入；两侧均可查询，memory ID 不同。可重复脚本运行通过，最终按各自 owner 清理测试记录。 |
| 跨用户记忆删除 | 通过 | Bob 删除 Alice 的 memory ID 返回 `deleted=0`；Alice、Bob 各自清理自己的记录。 |
| 工具身份伪造 | 通过 | Bob 在 `memory.search` 参数中伪造 `user_id=alice` 被拒绝；认证主体由服务器调用上下文提供。 |
| 无认证记忆访问 | 通过 | 未携带 API key 的 `/memory` 请求返回 `401`。 |
| confirm/feedback 所有者校验 | 通过 | Bob 确认 Alice 的待处理 checkpoint 返回 `404`；对 Alice 的任务调用 feedback 也返回 `404`。 |
| 情景/感知记忆 | 通过 | Alice 的真实图像任务写入情景及感知记录；Bob 对同一 session 查询时均为空。 |
| 输入/输出/通用文件资产 | 通过 | Alice 读取返回 `200`，Bob 读取相同引用返回 `404`；Bob 将 Alice 输入资产提交给 Agent 也返回 `404`。 |
| 用户级整理 | 通过 | 两个用户的整理操作分别扫描自身数据，未跨 owner 汇总。 |
| 短期上下文对话探针 | 观察 | 用户命名空间 checkpoint 的自动化测试通过；实测中模型曾把提问者自己的临时代号代替为他人代号，加入“只根据当前可见记录、否则 NOT_FOUND”约束后正确返回 `NOT_FOUND`。单凭回答文本无法确认实际读取集合；该结果不能据此认定读取了他人 checkpoint，仍需保留为模型回答稳定性观察。 |

可重复脚本：

```powershell
.\scripts\test-multiuser-memory.ps1 -ApiUrl http://127.0.0.1:8000 -AliceApiKey $aliceKey -BobApiKey $bobKey
```

2026-11-23 本机执行结果：`PASS: owner-scoped preference IDs, cross-user delete, tool identity spoof, and unauthenticated search.` 脚本使用唯一 marker，结束时分别清理 Alice/Bob 的测试偏好。

## 5. Qdrant 与历史数据

状态：记忆过滤索引已建立并验证；历史 owner 归属和 checkpoint 迁移保持未决，未改写旧数据。

| 核验项 | 状态 | 结果 |
| --- | --- | --- |
| 记忆 collection payload 索引 | 通过 | `imggen_agent_memory` 已创建 `user_id`、`session_id`、`memory_type`、`kind`、`id` 五个 `keyword` 索引；重复预览确认全部存在、无缺失。 |
| 历史 ownerless 记忆 | 保留未迁移 | 只读扫描 `31` 条 point，其中 `25` 条没有有效 `user_id`；迁移预览 `scanned=31, ownerless=25, assigned=0`。所有旧 payload 保持原样，不推测它们属于哪个用户。 |
| 知识 collection | 通过 | `imggen_agent_knowledge` 有 `17` 个知识 chunk；当前检索不使用 payload 过滤，因此不创建无用的 owner/filter 索引。 |
| SQLite checkpoint 旧记录 | 保留未迁移 | 只读检查有 `1,927` 条 checkpoints、`9,736` 条 writes、`144` 个不同 thread ID，其中 `129` 个不符合 UUID 格式，提示存在未命名空间化的历史 ID；仅凭 ID 格式不能可靠确定 owner。没有自动读取、删除或重写。 |
| 索引迁移可重复性 | 通过 | 新增 `app.migrations.ensure_memory_indexes`，默认只预览；需同时指定 `--apply` 与完全匹配的 `--confirm-collection` 才创建索引。迁移单测覆盖 preview、不兼容 schema 拒绝和幂等 apply。 |

索引迁移命令：

```powershell
python -m app.migrations.ensure_memory_indexes --preview
python -m app.migrations.ensure_memory_indexes --apply --collection imggen_agent_memory --confirm-collection imggen_agent_memory
```

## 6. 故障与诊断

状态：自动化故障路径通过；本轮没有主动停止本机依赖做真实故障注入。

| 核验项 | 状态 | 结果 |
| --- | --- | --- |
| 自动化诊断用例 | 通过 | `tests/test_diagnostics.py`、`tests/test_security.py`、`tests/test_feedback.py` 合计 `17 passed`。 |
| LLM / Planner 失败降级 | 通过 | 模拟 Planner 运行错误后走 fallback，记录错误原因和失败阶段，不将错误隐藏为模型成功结果。 |
| Qdrant/RAG 检索失败 | 通过 | 模拟自动知识检索失败时继续规划并记录 warning；健康检查在知识库启动索引失败时返回 `degraded`。 |
| 记忆写入失败 | 通过 | 辅助情景记忆失败不覆盖已完成生成；明确偏好写入失败则返回 failed 并说明未写入。 |
| ComfyUI 执行失败 | 通过 | 模拟 submit 成功但 result 失败时，最终状态为 failed、无输出，不误报 completed。 |
| 真实依赖故障注入 | 未执行 | 当前 Ollama、Qdrant、ComfyUI 与 Agent 均健康；为避免打断本机服务，本轮没有主动断开依赖。真实服务长时间运行和恢复行为仍需后续验证。 |

核验结束时 `/health` 为 `ok`，知识库为 `ready`，已索引 `17` 个 chunk。

## 7. 阶段发布

状态：第一阶段核心本地功能和主要真实链路已通过，但暂不标记完整发布完成。

- 文生图、Qwen 2509 参考图编辑、确认/取消、输出分析和多用户资产边界已实机通过；Qwen 2511 因缺少模型权重不在当前支持范围。
- 多用户 API 与记忆真实验收通过；Qdrant 过滤索引已建立。
- 25 条 ownerless 记忆及 SQLite 中的旧 checkpoint 保留未迁移，等待 owner 归属/保留决策。
- 真实依赖故障注入、长时间运行、部署网络隔离和 API key 生命周期管理未完成；不能宣称生产级多租户安全。
- 本记录创建时仓库尚未纳入 Git；当前仓库已由 Git 管理。本报告的工作流 SHA-256 仍对应原核验时的文件快照。
