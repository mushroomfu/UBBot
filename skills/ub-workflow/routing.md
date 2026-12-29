# 路由映射表与路由分析步骤

<!-- lint-allow: module-terms — 路由表是模块名的合法数据源（领域→module 映射），非模块词传播 -->

> 本文件是 ub-leader 路由分析阶段唯一读取的文件。路由分析阶段不读 manifest、不读 references 模块文档、不读源码——这些是下游 subagent 的职责。新增领域时只需更新本文件的映射表。

## 一、路由映射表

### 顶层入口：领域 → module → 关键词

| 领域 | module | 关键词 |
|------|--------|--------|
| UBASE/UNIC | ubase | ubase, unic, 网络驱动, nic, ethtool |
| CDMA | cdma | cdma, crystal-dma |
| UDMA/URMA | udma | udma, urma, jetty, ur |
| UMMU | ummu | ummu, mmu, 内存管理, mapt, s1, s2, iommu |
| UBUS | ubus | ubus, 总线驱动, ubfi, udev |

### 冲突关键词（模糊匹配多领域时列出所有候选）

| 关键词 | 候选领域 | 区分说明 |
|--------|---------|---------|
| dma | CDMA, UDMA/URMA | CDMA=Crystal-DMA(辅助总线); UDMA/URMA=DMA引擎 |
| 审查/review | 全部模块 | 需确认审查哪个领域的代码 |
| 设计 | 全部模块 | 需确认设计哪个领域 |
| UT/单元测试 | 全部模块 | 需确认测试哪个领域 |

## 二、路由分析步骤（0a-0e）

内部 5 步顺序执行，0a-0c 不停顿、不问用户，0d 是唯一一次用户交互（HARD STOP），0e 用户确认后执行。

### 0a. 识别参数

提取显式参数 `--module` / `--stage` / `--mode` / `--change-id`，保留 `--deploy` / `--stc` / `--ut` 等后续阶段 flags；同时识别原始需求中声明的环境事实（source-tree 源码树路径 / compile-host 编译机地址），记录备用于 develop dispatch 透传（见 dispatch-protocol.md 第二节）。前三项齐全 → 跳过关键词匹配，直接进 0b。有缺失 → 读本文件第一章"路由映射表"做关键词匹配 → 语义兜底。

`--change-id` 未显式传入时，按 `<module>-<short-desc>-<date>` 生成默认值（short-desc 从用户需求提取关键词）。

> 用户需求中可能包含行动指令（如"阅读代码""查看 xxx"），这些是需求描述的一部分，由下游 subagent 执行，leader 不直接执行代码阅读/探索。

判定完成后 → 0b（不停顿）。

### 0b. 判定流程类型与确定阶段链

根据 mode / stage / flags 判定流程类型，同时确定本次要走的完整阶段链：

| 流程类型 | 触发条件 | 阶段链 |
|---------|---------|-------|
| 只设计 | `--stage design` 或用户说"只设计/只做方案/不写代码" | `[requirement+design, design-gate]` |
| 完整开发 dev 模式 | 默认（`--mode dev`）；新增/修改/修复功能 + 需求描述 | `[requirement+design, design-gate, develop(patch+pre-review+compile+compile-fix), test, review, closeout]` |
| 完整开发 full 模式 | `--mode full` + `--deploy` | `[requirement+design, design-gate, develop(patch+pre-review+compile+compile-fix), test, review, verify, closeout]` |
| 单阶段直通 | `--stage test/review/verify` + `--change-id <id>` | `[核验前置产物 → 目标阶段]`（断点续跑/局部重跑：核验 workspace 前置产物后只跑该阶段，跑完即停不自动推进；仅限有独立 subagent 的阶段 test→ub-ut / review→ub-review / verify→ub-verify；核验标准见 skills/ub-workflow/leader-stages.md Dispatch 契约"前置检查"列 + closeout-checklist.md 产物表） |
| 探索 | `--mode explore` | `[explore]`（只产 exploration_notes.md） |

> test/review/verify 作为独立入口时必须绑定 `--change-id` 并通过前置产物核验（单阶段直通，见 skills/ub-workflow/leader-stages.md --stage 语义）；未核验前置产物不得执行。compile/patch 是 develop 内部子步骤，不提供直通（单独编译验证直接运行 ub-compile 脚本）。

上表的 test 是 post-dev / regression。下游读取 profile 后，若声明 pre-dev，必须在 design-gate 与 develop 之间插入能力检查、真实 baseline 测试和 red-ok；能力不足时阻断，不得把测试延后冒充 RED。`--ut` 在部署成功后由 Leader 另派 ub-ut 执行已启用的 ut-exec，并核验新回执。

判定完成后 → 0c（不停顿）。

### 0c. 创建 todo 列表

每一项 = 一个阶段或门禁，不包含"读 manifest"等元步骤。示例（完整开发 dev 模式）：

```
[ ] requirement+design（dispatch ub-design）
[ ] design-gate 门禁（HARD STOP）
[ ] develop（dispatch ub-develop；阶段含 patch+pre-review+compile+compile-fix，单次 dispatch 内部串行）
[ ] test（dispatch ub-ut）
[ ] review（dispatch ub-review）
[ ] closeout（inline）
```

创建后 → 0d（不停顿）。

### 0d. 声明流程计划（含 workspace 建立计划）并等待用户确认（HARD STOP）

**严格按以下模板输出，不得增补任何其他内容**（不输出需求摘要 / 需求要点 / 需求解读 / 模块特有知识 / 说明性文字等）。用户原始需求在 dispatch ub-design 时原文透传，不在 0d 展示。输出模板文本后，用 question tool 收集用户确认：

```text
流程计划

模块      {module id}
change-id {<module>-<short-desc>-<date>}
阶段链    {阶段链}

workspace 建立计划

目录      ub-workspace/changes/<change-id>/
初始化    workflow.started（knowledge_capture.py）
          retrieved.json（knowledge_registry.py retrieve）
```

question tool 参数：
- question: "以上流程计划是否确认？"
- options:
  - "确认，开始执行"
  - "调整参数"
  - "取消"

> 路由分析阶段只在此处（0d）与用户交互一次。0a-0c 内部顺序执行，不停顿、不问用户。workspace 建立计划作为流程计划的一部分在此展示，用户确认后才执行 0e 中的实际建立操作。

### 0e. 建立 workspace（用户确认 0d 后执行，无需再次询问）

用户确认 0d 的流程计划（含 workspace 建立计划）后，执行以下步骤：

1. 创建 workspace 目录：`ub-workspace/changes/<change-id>/`（已存在 = 续跑场景，跳过创建，目录内容不动）
2. 写 workflow.started 事件（**幂等**：knowledge_capture 对同一 change 已存在的 workflow.started 拒绝重复追加，保留原始启动事件——续跑不是新启动）：
   ```bash
   python -B skills/ub-workflow/scripts/knowledge_capture.py \
     --workspace ub-workspace/changes/<change-id> \
     --module <module> \
     --change-id <change-id> \
     --phase workflow \
     --skill ub-leader \
     --event-type workflow.started \
     --outcome started \
     --summary "workflow started"
   ```
3. 写 retrieved.json（检索已有知识作为 advisory context；续跑时重写 = 刷新检索，属预期行为）：
   ```bash
   python -B skills/ub-workflow/scripts/knowledge_registry.py retrieve \
     --project-root . \
     --workspace ub-workspace/changes/<change-id> \
     --module <module>
   ```
4. 进入起始阶段（dispatch 第一个 subagent）→ 加载 `dispatch-protocol.md`

> **续跑语义（阻断/失败/中止后以相同 change-id 重开完整链）**：workspace 已存在时，leader 不重建目录、不重复写 workflow.started，按 workspace 已有阶段产物与门禁状态判定**从哪个阶段继续**（已完成阶段的产物满足前置即跳过，如 design-gate 已通过且有 detailed_design.md 则直接进 develop；develop 无单阶段直通，续跑入口 = 完整链 + 相同 change-id）。退出前知识收尾的 supersede 语义见 workflow-gates.md。

## 三、阶段链总览

完整开发阶段链：

```
requirement → design(+delta spec+STC) → design-gate(HARD STOP) → [pre-dev test RED]
  → develop(patch+pre-review+compile+compile-fix) → test(UT) → [regression]
  → review → verify(deploy+stc-exec) → closeout
```

> develop 阶段子步骤（由 ub-develop subagent 单次 dispatch 内部串行执行）：实现（ub-develop skill）→ patch 生成（ub-patch skill）→ pre-review（checkpatch + SPDX/Kconfig，subagent 内联执行）→ apply patch + 编译 + compile-fix（ub-compile skill）。

## 四、阶段语义与能力状态

develop 阶段语义涵盖 implement + patch generate + pre-review + compile + compile-fix，全部子步骤已集成：
- develop subagent 单次 dispatch 内部串行执行四步：实现 → patch 生成 → pre-review → 编译 + compile-fix
- patch/pre-review/compile/compile-fix 无需独立 dispatch，compile 子步骤在 ub-develop subagent 内部闭环

> 方括号 `[...]` 为可选步骤，由 invocation flag 或 `_manifest.execution_policy` 启用：
> - `[pre-dev test RED]`：TDD 模式，design-gate 后、develop 前先写失败测试（`ub-ut --timing pre-dev`）。由 `_manifest.execution_policy.test_timing` 包含 `pre-dev` 时启用。pre-dev 调用**不要求 develop 产物**（无 patch/compile_report），runner 以 --baseline 模式测基线源码；评估采用 RED 特例（编译过 + 用例失败 = RED 达成，不进 Fix Loop），见 ub-ut SKILL.md。**leader 调度前置与 red-ok 判定见 skills/ub-workflow/leader-stages.md Dispatch 契约 test（pre-dev RED）行与 workflow-gates.md red-ok 门禁（timing 分支以该两处为准）**
> - `[regression]`：全量回归测试，test 后、review 前（`ub-ut --timing regression`）。由 `_manifest.execution_policy.test_timing` 包含 `regression` 时启用
