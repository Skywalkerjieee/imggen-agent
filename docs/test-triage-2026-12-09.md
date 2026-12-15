# 测试排查与修复清单（2026-12-09）

本次分诊和修复已完成。最终记录为 `267 passed, 18 skipped, 0 failed`，`ruff check .` 通过。下文保留 2026-12-09 的初始基线、逐项判定和提交记录，供追溯使用。

## 0. 基线

初始全量测试快照（2026-12-09，在普通终端执行）：

```
conda run -n imggen-agent python -m pytest -q
25 failed, 242 passed, 18 skipped
```

修复验收（直接调用 `imggen-agent` 环境 Python，避开 `conda run` 的 GBK 输出错误）：
按 A 组处理后 `14 failed, 253 passed, 18 skipped`；按 B/D/E 组处理后
`8 failed, 259 passed, 18 skipped`；完成 C 组判定及修复后
`267 passed, 18 skipped, 0 failed`，`ruff check .` 通过。

目标：`0 failed`，且 `ruff check .` 无错误。

> 注意：如果在受限沙箱/只读环境跑，`.pytest_tmp` 权限会导致 23 个用例在 setup 阶段报
> `PermissionError`，那是环境问题，不是代码问题。请用普通终端复现。

## 1. 执行规则（硬约束）

1. **先判定，再修。** 每条用例的结论只能是两种：
   - `TEST_STALE`：测试固化了已变更的契约（实现是对的，测试该改）；
   - `CODE_REGRESSION`：实现偏离了既有行为或需求（测试是对的，代码该修）。
2. 判定必须附证据：涉及的代码位置（`文件:行`）+ 行为差异 + 判断依据（需求文档、相邻实现、调用方）。
3. **禁止**用以下方式让测试变绿：
   - `pytest.mark.skip` / `xfail` / 删除用例；
   - 删除断言、把严格比较改成宽松比较（`==` 改 `in`、`assertTrue`）；
   - 为了迁就测试而修改业务语义（除非判定为设计变更，并同步更新 `docs/requirements.md`）。
   唯一例外是第 7 节（断言过严），且必须在 commit message 里说明"原严格断言为什么不合理"。
4. **分类型提交**，不要混：
   - `test: align <模块> tests with per-user graph factory`（只改测试）
   - `fix: restore <能力>`（只改代码，仅限 CODE_REGRESSION）
5. 每组修完立即跑全量 + `ruff check .`，把结果记入第 9 节。

## 2. 分诊总表（25 条）

| # | 用例 | 位置 | 组 | 判定 |
|---|---|---|---|---|
| A1 | test_text_to_image_only_submits_after_approval_and_returns_output | test_agent_acceptance.py | A | TEST_STALE |
| A2 | test_cancelled_generation_has_no_comfyui_or_memory_side_effects | test_agent_acceptance.py | A | TEST_STALE |
| A3 | test_asset_http_routes_require_auth_and_enforce_owner | test_assets.py | A | TEST_STALE |
| A4 | test_confirmation_revalidates_legacy_checkpoint_assets_and_identity | test_assets.py | A | TEST_STALE |
| A5 | test_feedback_revises_latest_completed_plan_and_rejects_stale_request | test_feedback.py | A | TEST_STALE |
| A6 | test_normal_run_reuses_previous_plan_and_latest_output_for_follow_up | test_feedback.py | A | TEST_STALE |
| A7 | test_confirm_and_feedback_cannot_resolve_another_users_checkpoint | test_security.py:133 | A | TEST_STALE |
| A8 | test_streamed_plan_waits_for_explicit_approval_before_comfyui | test_streaming_approval.py:69 | A | TEST_STALE |
| A9 | test_planner_confirmation_flag_cannot_skip_submit_after_user_approval | test_streaming_approval.py | A | TEST_STALE |
| A10 | test_rejecting_streamed_plan_cancels_without_submitting | test_streaming_approval.py | A | TEST_STALE |
| A11 | test_streamed_fallback_plan_includes_planner_error | test_streaming_approval.py | A | TEST_STALE |
| B1 | test_prompt_only_intent_never_submits_to_comfyui | test_agent.py:131 | B | TEST_STALE |
| B2 | test_sqlite_checkpoint_restores_session_and_supplies_history | test_agent.py:1626 | B | TEST_STALE |
| B3 | test_local_llm_client_parses_structured_plan | test_llm.py:28 | B | TEST_STALE |
| B4 | test_activity_summarizes_intent_plan_and_review_results | test_task_activity.py:23 | B | TEST_STALE |
| B5 | test_activity_includes_bounded_plan_artifacts_and_tool_statuses | test_task_activity.py:65 | B | TEST_STALE |
| B6 | test_task_payload_exposes_persisted_activity_and_generation_state | test_task_activity.py:131 | B | TEST_STALE |
| C1 | test_plan_review_repairs_prompt_fields_and_reports_repairs | test_agent.py:737 | C | CODE_REGRESSION |
| C2 | test_plan_review_restores_explicit_visual_negative_constraint | test_agent.py:765 | C | CODE_REGRESSION |
| C3 | test_plan_review_restores_explicit_reference_edit_target | test_agent.py:785 | C | TEST_STALE |
| C4 | test_plan_review_repairs_scene_anchors_without_copying_the_full_request | test_agent.py:815 | C | TEST_STALE |
| C5 | test_scene_mismatch_is_repaired_before_comfyui_submission | test_agent.py:865 | C | TEST_STALE |
| C6 | test_llm_plan_that_echoes_user_message_is_expanded | test_agent.py:1440 | C | CODE_REGRESSION |
| D1 | test_worker_records_started_and_completed_graph_stages | test_task_activity.py:182 | D | TEST_STALE |
| E1 | test_local_vision_client_sends_images_and_parses_review | test_vision.py:53 | E | TEST_STALE |

## 3. A 组：`graph_for_user` 契约漂移（11 条）

**根因**：`app/api/routes.py` 的四个入口已从 `app.state.agent_graph` 改为
`app.state.graph_for_user(user_id)`：

- `routes.py:221`（`run`）
- `routes.py:245`（`stream_agent`）
- `routes.py:283`（`confirm_agent`）
- `routes.py:616`（`feedback`）

`graph_for_user` 由 `app/main.py:255` 定义，无数据库时会回落到 `app.state.agent_graph`
（`main.py:272`）。测试仍伪造成 `SimpleNamespace(state=SimpleNamespace(agent_graph=graph))`，
于是抛 `AttributeError: 'types.SimpleNamespace' object has no attribute 'graph_for_user'`。

**统一修法**：不要逐个用例复制粘贴，在 `tests/conftest.py` 增加一个共享工厂：

```python
def fake_app(graph, **state):
    """模拟 create_app 暴露的 app.state；路由通过 graph_for_user(user_id) 取图。"""
    state.setdefault("graph_for_user", lambda user_id: graph)
    state.setdefault("agent_graph", graph)  # 兼容仍直接读 agent_graph 的 worker 测试
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**state)))
```

然后把 A1–A11 里手写的 `SimpleNamespace(...)` 替换成 `fake_app(graph, ...)`。
**不要**为了通过测试去改 `routes.py` 的取值方式。

**验收**：11 条全绿，且 `grep -rn "state=SimpleNamespace(agent_graph" tests/` 为空。

## 4. B 组：文案与格式断言（6 条）

共同特征：断言了**中文话术或消息格式的原文**，实现调整文案后必然失败。

| # | 断言 | 期望 | 实际 |
|---|---|---|---|
| B1 | `test_agent.py:131` | 响应含「未生成图像」 | `**提示词已准备完成，本轮未提交 ComfyUI。**` |
| B2 | `test_agent.py:1626` | 历史消息含「正向提示词：Create a mountain poster」 | 多行 Markdown 执行流程 + 「正向提示词」分栏 |
| B3 | `test_llm.py:28` | system prompt 含 `one to three coherent sentences without headings` | 已改为 Markdown 列表规则 |
| B4 | `test_task_activity.py:23` | 「计划检查：…」 | 「执行参数校验：…」 |
| B5 | `test_task_activity.py:65` | 「重写后提示词：」 | 「本轮提示词：」 |
| B6 | `test_task_activity.py:131` | 「重写后提示词：」 | 「本轮提示词：」 |

**修法原则**：

1. 优先把断言从「包含某句文案」改为「断言行为与结构」：
   - B1：断言 `result["status"] == "planned"`，且 `tool_calls` 不含 `comfyui.submit`；
   - B2：断言历史消息中出现了 prompt 文本本身，以及 `status == "completed"`；
   - B3：断言请求体结构（`response_format`、messages 角色、必须包含 workflow 白名单与工具名），
     不要断言整段 prompt 原文；
   - B4：断言 activity 事件的 `kind`/`stage`/`phase` 字段；
   - B5/B6：断言 details 的键与值，不要断言中文标签。
2. 如果某个文案确实是对用户的**正式输出**、要求长期稳定，用一个集中的快照测试
   （如 `tests/test_user_facing_wording.py`）来锁定，而不是散落在各功能测试里。
3. **不要**为了让测试通过就把文案改回去——先判断新文案是否更好；更好就改测试。

## 5. C 组：行为漂移（6 条，必须逐条判定）

这一组**不能直接改测试**。每条都要先回答：这是有意的设计变更，还是重构中丢掉了能力？

### C1 `test_plan_review_repairs_prompt_fields_and_reports_repairs`（test_agent.py:737）

- 期望：`reviewed.prompt == "A carefully edited image with a blue sky"`（已 strip）
- 实际：首尾仍带 `"  "`；同用例的 `report["status"] == "repaired"` 是通过的
- 检查：`agent_graph.py` 的 `review_agent_plan` 中 prompt / negative_prompt 的规范化逻辑
- 必须回答：首尾空白清理是有意移除，还是重构时丢了？

### C2 `test_plan_review_restores_explicit_visual_negative_constraint`（test_agent.py:765）

- 期望：负向提示词保留用户明确说的「描边」
- 实际：退回 `无特殊负面约束`
- 检查：`_explicit_visual_negative_constraints`（agent_graph.py:845）、
  `_preserve_explicit_negative_constraints`（agent_graph.py:862）及其调用点
  （:1863、:1947）
- 必须回答：关键词表是否被裁剪？调用顺序或触发条件是否变了？

### C3 `test_plan_review_restores_explicit_reference_edit_target`（test_agent.py:785）

- 期望：`report["status"] == "repaired"`
- 实际：`"passed"`
- 检查：`review_agent_plan` 中「参考图编辑目标」这一修复分支是否还存在
- 必须回答：该修复被合并进通用 prompt 修复，还是被删除了？

### C4 `test_plan_review_repairs_scene_anchors_without_copying_the_full_request`（test_agent.py:815）

- 期望：`report["status"] == "repaired"`
- 实际：`"passed"`
- 检查：同 C3；另外确认 `repairs` 列表是否仍然记录修复项

### C5 `test_scene_mismatch_is_repaired_before_comfyui_submission`（test_agent.py:865）

- 现象：`KeyError: 'scene_constraints'`
- 事实：**全仓已无 `scene_constraints` 字段**（`grep -rn scene_constraints app/` 无结果），
  测试在 :816、:817、:865 三处依赖它
- 必须回答：
  1. 该结构化子报告是改名、合并进 `repairs`，还是随重构删除？
  2. 删除后，「场景锚点修复」这项能力是否仍存在？用哪个字段可观测？
- 修法分支：
  - 有意删除 → 改测试，断言新的可观测字段，并在 `docs/requirements.md` 记录该变更；
  - 能力丢失 → 恢复实现，**不要**删测试

### C6 `test_llm_plan_that_echoes_user_message_is_expanded`（test_agent.py:1440）

- 期望：`state["plan"]["prompt"] != state["request"]["message"]`（模型把用户原话当 prompt 时应被展开）
- 实际：两者完全相同 → 展开逻辑没有触发
- 检查：`_requests_prompt_rewrite`（agent_graph.py:781）、`_fallback_positive_prompt`
  （agent_graph.py:684）、`plan_task` 中对「LLM 复读用户消息」的处理
- 必须回答：该防护是否被删除？还是触发条件（长度/关键词）变了？

## 6. D 组：私有函数签名变化（1 条）

`test_task_activity.py:182`：`TypeError: _invoke() missing 1 required positional argument: 'config'`

`app/worker.py:338` 现签名：

```python
async def _invoke(app, graph, command_id, task_id, graph_input, config):
```

测试仍按旧签名传 5 个位置参数，实际参数整体错位。修法：补 `graph` 与 `config`
两个实参，顺序对齐签名。

顺带建议（可选，不强制）：该测试直接调私有函数，建议改为通过 `run_task` 等公开入口验证；
若暂不改，至少加注释说明参数含义，避免下次重构再次错位。

## 7. E 组：断言过严（1 条）

`test_vision.py:53`：

```python
assert payload["options"] == {"temperature": 0, "num_ctx": 16_384}
```

实际多了 `num_predict: 1800`（新增输出长度上限），整字典相等比较因此失败。

修法：改为逐键断言关心的值，而不是整包相等：

```python
assert payload["options"]["temperature"] == 0
assert payload["options"]["num_ctx"] == 16_384
```

## 8. 验收标准

1. `conda run -n imggen-agent python -m pytest -q` → `0 failed`，跳过的 18 条保持原样（live smoke）。
2. `ruff check .` → 无错误。
3. `git status` 干净，改动集中在 `tests/`（A/B/D/E 组）与 `app/`（仅 C 组判定为回归的部分）。
4. 每个 CODE_REGRESSION 项单独一个 commit，message 写明「什么能力、被哪次重构弄丢、如何恢复」。

## 9. 结论记录表（请逐行填写后回报）

| # | 判定（TEST_STALE / CODE_REGRESSION） | 证据（文件:行） | 处置 | commit |
|---|---|---|---|---|
| A1–A11 | TEST_STALE | `app/api/routes.py:221,245,283,616`; `app/main.py:275` | 共享 `fake_app` 模拟按用户取图；资产路由的 FastAPI 测试补齐图工厂 | `75592c4` |
| B1 | TEST_STALE | `tests/test_agent.py:131`; 提示词任务状态为 `completed`，不执行提交 | 校验提示词包含在回复中、工具结果为空 | `81e64e8` |
| B2 | TEST_STALE | `tests/test_agent.py:1626`; 完成回复改为 Markdown 分栏 | 校验历史消息保留原提示词内容 | `81e64e8` |
| B3 | TEST_STALE | `app/llm/client.py:454`; 回复格式使用 Markdown 列表规则 | 校验请求的角色及 JSON 响应格式 | `81e64e8` |
| B4 | TEST_STALE | `app/task_activity.py:57`; 参数校验活动文案更新 | 校验新的活动文案和阶段字段 | `81e64e8` |
| B5 | TEST_STALE | `app/task_activity.py:165`; 计划活动标签为“本轮提示词”“执行工具” | 更新详情的精确断言 | `81e64e8` |
| B6 | TEST_STALE | `app/task_activity.py:165`; 持久化详情使用同一活动结构 | 更新持久化结果的精确断言 | `81e64e8` |
| C1 | CODE_REGRESSION | `app/services/agent_graph.py:922`; 复核只检查空值，未回写 strip 结果 | 恢复正负提示词去首尾空白及修复记录 | `3ebc425` |
| C2 | CODE_REGRESSION | `app/services/agent_graph.py:845,930`; 显式排除只在规划阶段保留 | 复核时也保留用户明确的负面视觉约束 | `be92e11` |
| C3 | TEST_STALE | `app/services/agent_graph.py:886`; 复核已取消场景重写 | 校验模型提示词及负面提示词保持原文 | `81e64e8` |
| C4 | TEST_STALE | `app/services/agent_graph.py:886`; 复核已无场景锚点修复 | 精确校验复核报告与提示词原文 | `81e64e8` |
| C5 | TEST_STALE | `app/services/agent_graph.py:886`; 已取消 `scene_constraints` 子报告 | 校验实际提交的是经参数校验的模型提示词 | `81e64e8` |
| C6 | CODE_REGRESSION | `app/services/agent_graph.py:1835`; 模型复读用户原文时未触发扩写 | 仅对明确要求重写且复读原文的图像任务调用兜底扩写 | `9d936e7` |
| D1 | TEST_STALE | `app/worker.py:338`; `_invoke` 新增 `graph` 参数 | 测试传入正确图实例及原配置 | `81e64e8` |
| E1 | TEST_STALE | `app/vision.py`; 视觉请求新增 `num_predict=1800` | 分别精确校验三个关键选项；旧整包断言会拒绝合法新增字段 | `81e64e8` |

真回归为 C1、C2、C6：分别影响提示词首尾空白、用户明确排除的视觉元素，
以及模型复读用户指令时的提示词展开。三项均由 `tests/test_agent.py` 中的原有用例覆盖。
C3–C5 的场景自动重写已按 `docs/requirements.md` 第 5.3 节明确撤销，
相关测试改为校验复核不会污染模型撰写的提示词。清理原有 Ruff 报错的提交为 `95d02e4`。
