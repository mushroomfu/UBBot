---
name: ub-workflow
description: |
  ub-workflow skill 目录的工具包索引。
  agent 的完整行为规范在 agents/ub-leader.md（职责范围 + 输入契约 + 流程类型定义 + Dispatch 契约 + 执行流程 + 核心禁止行为）。
  本目录存放 agent 执行时按需读取的协议文档和调用的脚本。
---

> **路径解析规则（执行本 skill 前必读）**
>
> 1. 确定 BUNDLE_ROOT（本工作流 bundle 的根目录，即 skills/、agents/、
>    references/ 所在的目录）：
>    - 优先读环境变量 `UB_BUNDLE_ROOT`（安装时写入，值为 bundle 根目录绝对路径）；
>    - 若未设置：优先使用安装默认目录 ~/.ub-workflow（存在时）；源仓开发态再解析
>      本 skill 所在目录的真实物理路径后
>      向上两级即 bundle 根（bash 里 `pwd -P` 可以穿透 Windows junction）。
> 2. 本 skill 目录 = `BUNDLE_ROOT/skills/<本 skill 的名字>`。正文中不带目录的
>    裸文件名（如 routing.md）和 `scripts/` 开头的路径，都在本 skill 目录内解析；
>    执行脚本一律用 BUNDLE_ROOT 下的副本（安装到 ~/.claude/skills/ 的副本仅供
>    平台发现，不从那里执行脚本）。
> 3. `references/`、`skills/`、`agents/` 开头的路径，以及 lint.py、smoke.py，
>    一律以 BUNDLE_ROOT 为前缀解析。
> 4. `ub-workspace/` 和用户源码的路径相对当前工作目录解析，不加前缀。
> 5. closeout 归档写入 `BUNDLE_ROOT/references/<module>/behavior/`。
> 6. 读取上述文件报"不存在"时，先执行 `echo $UB_BUNDLE_ROOT` 检查第 1 步，
>    禁止凭猜测改写路径。

# ub-workflow skill 目录 — 工具包索引

> ub-leader 是 primary agent。agents/ub-leader.md 定义其行为契约（身份、参数、dispatch 契约、执行流程、禁止行为）；本目录的协议文档定义其执行方法（路由分析步骤、门禁规则、dispatch 构造、closeout 步骤）。

## 协议文档（agent 执行时按需读取）

| 文件 | 用途 | 读取时机 |
|------|------|---------|
| `routing.md` | 路由映射表 + 路由分析步骤(0a-0e) + 阶段链 + workspace 建立 | 路由分析阶段（一次性，全程首步） |
| `workflow-gates.md` | 门禁规则 + 自动推进 + 失败回退 + 退出前知识收尾 + severity 策略 | 每次 subagent 返回后判断时 |
| `dispatch-protocol.md` | dispatch prompt 构造规则 + 模板 + 返回判断方式 | 每次 dispatch subagent 时 + 收到返回判断时 |
| `closeout-protocol.md` | closeout 详细步骤 + 知识生命周期（finalize/ingest） | closeout 阶段 |
| `closeout-checklist.md` | closeout 前置核验清单（全阶段产物齐全且正确） | closeout 各步骤之前 |
| `archive-protocol.md` | 归档合并策略（delta spec 合并到 behavior spec 的规则） | closeout 归档子步骤 |
| `explore-protocol.md` | explore 模式的探索方法 | explore 流程类型时 |
| `change-workspace.md` | change workspace 布局 + delta 格式 + Double Checkpoint | 建立 workspace（routing 0e）+ closeout 归档时（布局与 delta 格式参考） |
| `knowledge-promotion.md` | 知识注册、晋升、回滚与启动检索协议（P1） | closeout register-learning（ingest/retrieve/rollback 语义参考） |

## 脚本（agent 通过 bash 调用）

| 脚本 | 用途 | 调用时机 |
|------|------|---------|
| `scripts/knowledge_capture.py` | 写入 workflow 生命周期事件 | workspace 建立后（workflow.started）+ 各阶段终态（review 由 Leader 在完整性检查后代写） |
| `scripts/knowledge_registry.py` | retrieve 生成 retrieved.json / ingest 注册候选知识生成 registry-receipt.json | workspace 建立后（retrieve）+ closeout 阶段（ingest） |
| `scripts/knowledge_finalize.py` | 结晶事件流 → 生成 episode.json + candidates.json | closeout 阶段 |
| `scripts/archive_spec.py` | 将 delta spec 合并到 references/<module>/behavior/<domain>/spec.md | closeout 归档子步骤 |
| `scripts/closeout_checklist.py` | 机读核验 closeout 前全阶段产物存在且非空 | closeout 前置核验时 |
| `scripts/change_context.py` | 双基线核验（init / begin-attempt / verify-series，change_base_commit 与 attempt_start_commit） | routing 0e 建立 workspace 后 + develop 各次 attempt 前后 |
| `scripts/tree_snapshot.py` | 内容级源码树快照（capture / compare） | review 与 verify 阶段的 L3 快照核验 |
| `scripts/codegraph_explore.py` | 代码图谱探索 | explore 流程类型时 |
| `scripts/verification_contract.py` | 执行回执 v3 的 context、generation 和报告绑定 | 验证派发前及执行完成后 |
| `scripts/red_gate.py` | 隔离基线 RED 执行与 red-ok 校验 | pre-dev、develop 派发前及 closeout |
| `scripts/source_snapshot.py` | 可信摘要锚定的源码前后快照 | 只读子代理派发前与返回后 |
| `scripts/runner_report.py` | 原生 runner 的产物和输入绑定 | compile/test 执行时 |
| `scripts/runner_inputs.py` | 冻结并复检原生输入 | runner 执行前后 |
| `scripts/patch_series.py` | 共享补丁序列解析 | 绑定及应用补丁前 |
| `scripts/spec_contract.py` | 逐 Requirement/Scenario 格式校验 | lint 与 archive 解析时 |

## 目录结构

```
skills/ub-workflow/
├── SKILL.md                      # 本文件（工具包索引）
├── routing.md                    # 路由映射表 + 路由分析步骤
├── workflow-gates.md             # 门禁规则 + 自动推进 + 失败回退
├── dispatch-protocol.md          # dispatch prompt 构造 + 返回判断
├── closeout-protocol.md          # closeout 步骤 + 知识生命周期
├── closeout-checklist.md         # closeout 前置核验清单
├── archive-protocol.md           # 归档合并策略
├── explore-protocol.md           # explore 模式
├── change-workspace.md           # change workspace 布局 + delta 格式（from _shared/）
├── knowledge-promotion.md        # 知识注册/晋升/回滚协议（from _shared/）
└── scripts/
    ├── archive_spec.py           # 归档合并
    ├── closeout_checklist.py     # closeout 前置产物核验
    ├── knowledge_capture.py      # 知识事件捕获
    ├── knowledge_finalize.py     # 知识结晶
    ├── knowledge_registry.py     # 知识注册
    ├── verification_contract.py # 执行回执 v3 的 context、generation 和报告绑定
    ├── red_gate.py # 隔离基线 RED 执行与 red-ok 校验
    ├── source_snapshot.py # 可信摘要锚定的源码前后快照
    ├── runner_report.py # 原生 runner 的产物和输入绑定
    ├── runner_inputs.py # 冻结并复检原生输入
    ├── patch_series.py # 共享补丁序列解析
    ├── spec_contract.py # 逐 Requirement/Scenario 格式校验
    └── codegraph_explore.py      # 代码图谱探索
```

## 提交前检查

有明确 JSON 交付契约时，将模型自己的完整草稿通过标准输入交给已安装的检查器。命令中的 WORKFLOW 取 W01 至 W05，WORKSPACE 是该次任务的公开工作目录。也可在客户端调用已挂载的 `ubbot_preflight` 工具。

```text
python -I -B <BUNDLE_ROOT>/skills/ub-workflow/scripts/submission_preflight.py WORKFLOW --workspace WORKSPACE < draft.json
```

检查器只读公开输入、实际工具回执和按需取得的观测。退出码 0 表示没有阻断项，1 表示有待核对的错误。逐项核对警告，修正后重检，再由原作者提交。检查器不生成答卷、不修改原文、不判分。保留工作区的本次运行回执，避免混用不同会话的结果。
