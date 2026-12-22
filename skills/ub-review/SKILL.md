---
name: ub-review
description: |
  Use when: 已有显式 `--module <id>` 且 `test` 与 `compile` 均已通过，需要跨个体审查代码、规范、安全、兼容性和残留风险。
  review 依赖 compile 产出的最终 patch（含 compile-fix 修改）+ test 产出的 test_report + design 产出的 detailed_design。
  Not for: 自审、reviewer 直接改码、跳过修复后的重新验证。
  Output: `module_review_report.md` + 阻塞 finding 决议。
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

# ub-review — 通用独立审查

`review` 语义阶段执行 skill。质量门禁核心，**不可省、不可自审**（家规铁律）。

## 跨个体硬约束

- reviewer 与 writer/fixer **必须不同个体**。
- reviewer **只出报告**，不改代码；修复由 writer/fixer 做。
- 若某轮 reviewer 亲自改了码，下一轮复审**必须换另一位 reviewer**。

## 输入契约

```
--module <id>
workflow context: --workspace <path> + --change-id <slug>（编排调用时必填；standalone 可无）
源码变更 + detailed_design.md + delta_spec（如有）+ test_report.md
patch/*.patch + patch_report.md + pre_review_report.md（来自 develop 的 compile 子步骤，最终版本含 compile-fix 修改）
注入：references/_shared/kernel-conventions
注入：references/<module>/ 中 _manifest.phase_references.review（默认 conventions.md）
可选注入：_manifest.behavior_root 下相关 behavior spec
```

> **patch 是必需输入**（来自 develop compile 子步骤产出的最终 patch）。review 审查的是 compile 后的最终代码状态（含 compile-fix 修改），通过 patch 体现。patch 合规性审查维度不可降级跳过。

## 方法（模块无关）

审查维度：代码质量、_shared + 模块 conventions 合规、安全敏感路径、并发/资源、兼容性（KABI/ABI 若适用）、与设计一致性、patch 合规性审查（`patch/*.patch` 来自 develop 的 compile 子步骤，审查 patch 内容与代码一致性 + 社区元数据合规性）、回归风险。
patch 合规校验项与 `ub-patch` SKILL.md 的 validate 表一致：命名规范 / 元数据完整性 / Signed-off-by 实名 / separator 空行 / SPDX / checkpatch / Assisted-by（AI 辅助时必填且唯一 AI 标签）/ openEuler 分支合规。
四维度必查（按 `_manifest.execution_policy.enabled_substeps.review`）：
- **completeness**：`detailed_design.md` 中的设计项是否全部落到实现、测试和报告。
- **correctness**：实现是否符合设计意图、behavior Requirement/Scenario（如有）与 delta。
- **coherence**：命名、错误处理、资源姿态和边界选择是否反映设计决策，而非局部补丁堆叠。
- **code-reuse**：实现是否优先复用了驱动内已有 helpers；是否有重复实现已有功能；是否对 EXPORT 符号做了不必要的 wrapper。**检查前先搜索代码库确认声称的"可复用接口"真实存在且覆盖该场景 → 避免误报**（参考 `_shared/kernel-conventions.md` 代码复用优先规则 + `_shared/design-conventions.md` §6 禁止套壳）。
按 `_manifest.execution_policy.enabled_substeps.review` 追加规范审查、静态检查、维护者审查。

### static-check 子步骤定义（工具类静态检查）

- **内容**：机器执行的源码/patch 静态分析——checkpatch（格式/风格，已在 develop pre-review 执行）、sparse（类型级：地址空间违规、未配对锁）、coccinelle（语义模式：未检查返回值、资源泄漏）等；具体工具集按模块 manifest 启用项 + 模块 conventions 确定。
- **执行归属**：工具由 **develop 阶段**运行（ub-develop 在 pre-review/compile 子步骤中经远程编译机执行），结果连同工具版本、原始输出摘要与 patch 指纹写入 `pre_review_report.md` 静态检查段。**reviewer 不运行工具**（reviewer 全程只读，bash 白名单仅 knowledge_capture.py 且由 leader 代写时连它也不跑）——review 审查该段报告：核对工具是否真跑（有原始输出引用）、finding 是否如实转录、未覆盖检查项的边界是否声明。
- **红线**：静态检查段缺失或工具未运行时，不得在 module_review_report.md 中把该项标为通过；按 blocking finding 处理（输入缺失，见 agents/ub-review.md L1）。

逐条 finding 标 severity + 受影响文件 + 建议。

## 使用边界

- **Use when**：主干验证全绿；修复后复审。
- **Not for**：writer/fixer 审查自己的代码；只给笼统“看起来可以”。
- **灰例**：reviewer 必须接管修复时，当前 review 终止，下一轮更换 reviewer。

## review-fix 闭环（由 ub-leader 驱动）

```text
independent review
  ├─ blocking severity（默认 high+medium）全部修复或 waive → 放行进 verify
  └─ 有问题 → writer/fixer（ub-develop）修 → 回跑 develop 的 compile 子步骤（重新 patch + 编译）→ test → 重新 independent review → …直到收敛
```

## 输出契约（产物责任分离，WF-10）

reviewer 运行为 edit: deny + bash: deny：**不落盘任何文件、不执行任何脚本**；框架权限不得阻止报告与知识事件落盘——落盘责任在受控 writer（ub-leader）。

- reviewer MUST 随返回提交：`status`（completed/failed/blocked）+ `report_body`（完整报告正文）+ 结构化 `findings` + `summary` + `knowledge_event` 终态事件载荷（按 `_shared/knowledge-lifecycle.md`，含 `correlation-id`，绑定 `module_review_report.md`）。若 `knowledge_capture.py` 执行被环境拦截（agent bash 白名单误拦、依赖缺失等），将事件 payload 原样放入返回消息并标注 `knowledge_capture: delegated`，由 leader 代为落盘——不得因此跳过事件、也不得虚写事件成功。
- leader（受控 writer）依 `report_body` 原样持久化 `module_review_report.md`，并调 `knowledge_capture.py` 代写 `review.completed`、`review.failed` 或 `review.blocked` 终态事件。落盘时序硬性（R6-1）：reviewer 返回后**先**通过前后快照对比（compare exit 0，见下方"源码完整性"）**再**落盘报告与事件；compare 失败时严禁落盘（本轮无效，直接更换 reviewer 重派）——先落盘会让报告文件在 workspace 位于 source-tree 内时成为新增 untracked 条目，把只读 reviewer 误判为越界改码。失败与复审共用 `correlation-id`；finding、根因和验证只写报告中已核实事实。不得询问是否学习，也不得直接修改正式 reference。
- standalone 调用缺少 workflow context 时不得虚构 workspace/change-id；明确返回 `knowledge_capture: not_applicable`（此时无 leader 代写，报告正文仍须完整返回给调用方）。

`module_review_report.md`（即 `report_body` 内容）：findings（severity/文件/决议）、必修项、残留风险、放行结论。

**源码完整性（代替"git diff 必须为空"的脆弱检查）**：leader 在 review dispatch 前后分别用 `skills/ub-workflow/scripts/source_snapshot.py` 对 source-tree 执行 `capture`（记录 head、staged/unstaged/untracked 集合、删除状态、逐文件内容摘要、暂存区 index blob/mode（含覆盖全部索引的 index 摘要，防"改暂存区但复原工作区"的绕过）与全库 tracked 文件的工作区原始字节指纹（防 core.autocrlf 下 LF↔CRLF 改写这类 git diff/status 不可见的篡改）），返回后用派发前可信调度上下文保存的完整摘要执行 `compare --expected-before-digest <trusted-digest>`：

- 完全一致 → 证明两个观测点的源码状态一致（不替代 OS 写权限隔离）；**源码树已有未提交改动不影响判定**（对比的是一致性而非空，不误报；快照自身输出与对应 before/after 文件精确排除出 untracked 集合；其他 `.integrity/` 路径和 snapshot 文件不自动排除，workspace 位于 source-tree 内时前后快照互不误报）。
- 任何分歧 → 本轮审查无效，reviewer 越界修改即使随后返回 PASS 也不能通过；**严禁落盘 module_review_report.md 与终态事件**；必须更换另一位 reviewer 复审（见跨个体硬约束）。
- 时序（R6-1）：reviewer 返回后 leader 第一时间 capture 后快照并 compare，exit 0 后才落盘报告与终态事件（顺序颠倒会把不在 `.integrity/` 下的报告文件误判为 reviewer 越界改码）。

## Acceptance

- [ ] blocking severity（默认 high+medium）已修复或显式 waive（记录批准人）。
- [ ] completeness / correctness / coherence / code-reuse 已执行；缺 behavior spec 时只降级 correctness/coherence 的 behavior 部分，不跳过设计一致性。
- [ ] **patch 合规性审查已执行**（审查 compile 产出的最终 patch 内容与代码一致性 + 社区元数据）；patch 缺失时阻断，不得降级跳过。
- [ ] code-reuse 维度已执行：无重复实现、无不当套壳；标记的"应复用"接口经代码库搜索验证真实存在。
- [ ] reviewer ≠ writer 已满足（按实际执行实例判定，角色改名不满足）。
- [ ] 报告与知识事件由受控 writer（leader）依返回的 report_body / knowledge_event 落盘，reviewer 未自行写文件或执行脚本。
- [ ] 源码完整性以前后快照对比证明：已有未提交改动不误报；reviewer 越界修改必被捕获（本轮无效 + 更换 reviewer）；报告与终态事件仅在 compare exit 0 后落盘（时序未颠倒，compare 失败零落盘）。
- [ ] 修复后已回跑 compile 并复审。

## Common Mistakes

- reviewer 顺手改码后继续放行 → 该轮失去独立性，必须换 reviewer；即使返回 PASS 也不接受（前后快照对比必捕获）。
- 用"git diff 为空"判定 reviewer 未改码 → 源码树可能存在合法既有未提交改动（误报），且空 diff 无法证明前后一致 → 用 source_snapshot.py 前后快照对比。
- 以 edit: deny / bash: deny 为由省略报告或知识事件 → 产物责任分离：reviewer 返回 report_body / knowledge_event，leader 落盘；报告缺失 = L2 校验失败。
- 把没有 behavior spec 当成跳过 correctness/coherence → 只能降级 behavior 子检查，设计一致性仍要审。
- 只做代码 review 不执行已启用的规范/静态/维护者审查 → 按 manifest 补齐；静态检查段缺失按 blocking finding 处理（工具归 develop 跑，reviewer 审报告不跑工具）。
- 未搜索代码库就标记"应复用已有接口" → 先验证已有接口真实存在且覆盖该场景（`kernel-conventions.md` 代码复用优先规则）。


reviewer 仅返回 findings、report_body、knowledge_event，不执行脚本或写文件。Leader 按 `references/_shared/artifact-contracts.md` 的执行回执 v3，在派发前 begin 并保存快照可信摘要，返回后先完成完整性比对，之后才落盘报告、事件并 complete 本轮 generation；旧报告不能补签。
