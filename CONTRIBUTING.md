# 贡献与分支规范

> 本文件同时约束人和 AI（Codex）。任何提交、PR、代码修改都必须符合这里的规则。
> 规则用编号引用，评审时直接说「违反 CM-3」「缺少 BR-2」即可。

## 0. 适用方式

交给 Codex 执行任务时，在任务开头加一句：

> 遵循仓库根目录的 `CONTRIBUTING.md`。开工前先说明：你打算开哪个分支、要改哪些文件、属于哪一类变更（feat/fix/chore/docs/refactor/test）。

Codex 的职责边界见第 7 节：**它负责改代码和本地提交，推送与开 PR 由人完成。**

---

## 1. 分支模型（BR）

- **BR-1** `main` 是受保护分支，只能通过 PR 合入。任何人（包括仓库所有者）不得直接 push。
- **BR-2** 禁止对 `main` 执行 `git push --force`。
- **BR-3** 每个分支从最新的 `main` 切出，命名格式：

  | 前缀 | 用途 | 示例 |
  |---|---|---|
  | `feat/` | 新功能 | `feat/knowledge-hybrid-retrieval` |
  | `fix/` | 修缺陷 | `fix/preserve-explicit-negative-constraint` |
  | `refactor/` | 不改变行为的重构 | `refactor/split-app-tsx` |
  | `test/` | 只加/改测试 | `test/plan-review-contract` |
  | `docs/` | 只改文档 | `docs/branch-policy` |
  | `chore/` | 构建、CI、依赖 | `chore/ci-branch-filter` |

  名称用小写字母、数字、连字符；不出现中文、空格、下划线。

- **BR-4** 一个分支只做一件事。分支存活超过 3 天或与 `main` 分叉超过 20 个提交时，必须先合并最新 `main`（`git merge origin/main`，不要 rebase 已推送的分支）。
- **BR-5** 合并后删除远端分支。仓库已开启 "Automatically delete head branches"，不要手动保留。

## 2. 提交规范（CM）

- **CM-1** 使用 Conventional Commits，格式：

  ```
  <type>(<scope>): <subject>

  <body：为什么改，可中文>

  refs #<issue>  或  Closes #<issue>
  ```

- **CM-2** `type` 只能是：`feat` `fix` `refactor` `test` `docs` `chore` `perf` `style`。
  `style` 仅用于纯格式（不改变行为）。**不允许用 `style` 夹带逻辑修改。**

- **CM-3** `subject` 用英文祈使句，≤ 72 字符，结尾不加句号。
  示例：`fix: preserve explicit visual exclusions during plan review`

- **CM-4** 一次提交只包含一个逻辑变更。以下内容**禁止**出现在提交里：
  - 被注释掉的代码；
  - 调试用的 `print()` / `console.log`；
  - 与本次变更无关的格式化、重命名、空行调整；
  - `data/`、`.env`、临时文件（`.gitignore` 已覆盖，若发现被跟踪立即处理）。

- **CM-5** 修复类提交必须在 body 里写清：现象 → 根因 → 修法。这一段半年后就是你的排查记录。

- **CM-6** 提交信息不得使用「update」「修改」「fix bug」这类无信息量的 subject。

## 3. PR 规范（PR）

- **PR-1** 一个 PR 只实现一个目的：要么加功能，要么修缺陷，要么重构。**禁止混做。**
- **PR-2** diff 规模：业务代码 ≤ 400 行（不含 `package-lock.json`、生成物、测试快照）。超过则拆成多个 PR。
- **PR-3** PR 描述必须包含四段（模板见第 8 节）：为什么改 / 改了什么 / 怎么验证 / 风险与回滚。
- **PR-4** 合并前必须满足：
  - CI（`CI / checks`）通过；
  - 分支已包含最新 `main`；
  - 自己在 GitHub 的 Files changed 里逐文件看过一遍。
- **PR-5** 合并方式只允许 **Squash and merge**。禁止 merge commit、禁止 rebase merge。
- **PR-6** 行为变更（不只是重构）必须在 PR 描述里单独列出「用户可见的变化」，哪怕很小。
- **PR-7** PR 中不得包含未经说明的新依赖。新增依赖必须在描述里写：为什么需要、有没有更轻的替代。

## 4. 代码注释规范（CMT）—— 本次重点

**目标：让评审只看 diff 就能理解「为什么改」，而不是靠猜。**

### 4.1 强制注释的场景

以下情况**必须**有注释，缺一条即视为未完成：

- **CMT-1 行为变更**：改动改变了对外行为时，在改动处用 1–3 行说明原因，而不是描述新代码在做什么。
- **CMT-2 降级与兜底**：任何 `try/except`、`fallback`、`if not x: return 空` 的分支，说明它保护的是什么故障、降级后丢失什么能力。
- **CMT-3 外部契约假设**：调用 ComfyUI / Ollama / Qdrant / Keycloak 等外部系统时，注明依赖了对方的哪个行为（字段名、状态码、返回结构），以及对方变化时会怎样。
- **CMT-4 魔数与阈值**：所有非 0/1/空 的常量（超时、上限、权重、阈值）必须说明取值依据，或在常量定义处注明「经验值，调整需重跑评估集」。
- **CMT-5 顺序与并发**：有先后依赖、幂等要求、重试、加锁的逻辑，说明为什么这个顺序不能改。
- **CMT-6 安全边界**：涉及 owner 校验、路径校验、URL 校验、权限判断的分支，说明它在防什么攻击。
- **CMT-7 绕过与特例**：任何「正常情况下不该走到这里」的分支，必须写明触发条件和后续清理计划。

### 4.2 修改既有代码时的附加要求

- **CMT-8 同步更新旧注释**：修改了某段逻辑，必须检查它上方的注释是否仍然成立。**过期注释比没有注释更有害**，属于必须修复项。
- **CMT-9 删除即说明**：删除一段分支或能力时，在 PR 描述和提交 body 里说明「删了什么、替代方案是什么」，不要静默删除。
- **CMT-10 保留原意**：不要为了「看起来更清晰」重写别人的注释，除非它确实错了。

### 4.3 注释的写法

- **CMT-11** 注释回答「为什么 / 约束 / 后果」，不回答「这行在做什么」。
- **CMT-12** 函数级 docstring 写清：职责、输入前置条件、副作用（写库、发请求、改文件）、失败时的行为。
- **CMT-13** 禁止逐行翻译式注释、禁止 `# 返回结果`、`# 循环`、`# 判断是否为空`。
- **CMT-14** `TODO` 必须带负责人和触发条件：`# TODO(zhangjiyuan): 等 Qdrant 升级到 x.y 后移除该兼容分支`。
- **CMT-15** 语言：跟随所在文件的现有风格；新文件用中文；对外 API 的 docstring 用中文并写清副作用。
- **CMT-16** 注释与代码同一次提交。不允许「先提交代码，下次补注释」。

### 4.4 正例 / 反例

```python
# ❌ 反例：描述代码在做什么，零信息量
# 检查记忆是否为空
if not memories:
    return []

# ✅ 正例：说明为什么这样处理、丢失什么
# 自动上下文只是增强信息：Qdrant 或 embedding 暂时不可用时，
# 主任务仍应在没有该类记忆的情况下继续，故障原因记入诊断。
if not memories:
    return []
```

```python
# ❌ 反例：魔数没有依据
if score < 0.35:
    return []

# ✅ 正例：说明阈值口径与调整方式
# 与 KNOWLEDGE_QDRANT_SCORE_THRESHOLD 保持一致；改动需重跑
# `python -m app.knowledge.evaluation` 并对比 context precision。
if score < settings.knowledge_qdrant_score_threshold:
    return []
```

## 5. 测试规范（TS）

- **TS-1** 行为变更必须伴随测试：新功能加正例，修缺陷先写能复现的用例。
- **TS-2** 禁止用 `pytest.mark.skip`、`xfail`、删除断言、放宽断言来让测试变绿。
- **TS-3** 断言行为与结构（状态、字段、调用序列），不要断言中文话术或提示词原文；确需锁定文案时集中到快照测试。
- **TS-4** 提交前必须本地通过：

  ```powershell
  conda run -n imggen-agent python -m pytest -q
  conda run -n imggen-agent python -m ruff check .
  ```

  两个命令的输出必须贴进 PR 描述（或由 Codex 在交接时附上）。

- **TS-5** 新增测试放在 `tests/`，文件名与被测模块对应；不以 `test_` 结尾的辅助模块放 `tests/support/`。

## 6. 文档规范（DOC）

- **DOC-1** 行为变更必须同步更新受影响的文档：`README.md`、`docs/requirements.md` 或对应验收文档。
- **DOC-2** 新增能力如果改变了「第一阶段范围」，必须在 `docs/requirements.md` 的状态表中更新。
- **DOC-3** 不写「已完成」而没有证据。验收结论必须能指到一个命令、一次测试输出或一段日志。

## 7. AI（Codex）协作约定

- **AI-1** 开工先报方案：分支名、涉及文件、变更类型、是否影响现有测试。**方案未确认前不改代码。**
- **AI-2** 不得直接操作 `main`，不得 `git push`、不得创建 tag。本地提交到功能分支后停手。
- **AI-3** 不得修改与本任务无关的文件；不得「顺手」格式化整文件、重排 import、重命名变量。
- **AI-4** 不得删除或弱化现有测试来让 CI 变绿；如果认为某个测试已过期，先说明理由并给出替代断言。
- **AI-5** 修改代码必须遵守第 4 节，**尤其是 CMT-1 / CMT-2 / CMT-4 / CMT-8**。
- **AI-6** 交接物 = 分支 + 提交 + PR 描述草稿 + 测试与 lint 输出。PR 描述按第 8 节模板写，由人复制到 GitHub。
- **AI-7** 不确定时先提问，不要猜需求。猜测造成的返工比多问一句更贵。

## 8. PR 描述模板

````markdown
## 为什么
Closes #<issue 或写清动机>

## 改了什么
- 
- 

## 用户可见的变化
<!-- 无行为变更就写「无」 -->

## 怎么验证
```powershell
conda run -n imggen-agent python -m pytest -q
conda run -n imggen-agent python -m ruff check .
```
结果：
- pytest: 
- ruff: 

## 风险与回滚
- 风险：
- 回滚：`git revert <sha>`
````

## 9. 合并前自检清单

- [ ] 分支名符合 BR-3，一个分支只做一件事
- [ ] 提交信息符合 CM-1～CM-6
- [ ] diff ≤ 400 行业务代码，没有夹带无关改动
- [ ] 改动的代码有符合第 4 节的注释，旧注释已同步更新
- [ ] 有覆盖行为变更的测试，未使用 skip/xfail
- [ ] pytest 与 ruff 本地通过，输出已记录
- [ ] PR 描述四段齐全，用户可见变化已说明
- [ ] 受影响的文档已更新
- [ ] 自己在 Files changed 逐文件看过一遍
