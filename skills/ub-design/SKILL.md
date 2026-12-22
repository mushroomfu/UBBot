---
name: ub-design
description: |
  Use when: 已有显式 `--module <id>` 和原始需求，需要产出可实施详细设计。
  Not for: 直接编码、猜测未加载的模块知识、绕过 hard gate。
  Output: `detailed_design.md` + 行为变更时的 `delta_spec` 初版 + 可选 `tasks.md`（task-breakdown 启用时），覆盖需求映射、架构评估、接口、数据结构、错误处理、兼容性与测试策略。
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

# ub-design — 通用详细设计

`design` 语义阶段执行 skill。对任意 UB 模块用**同一套设计方法**，模块差异由 `references/<module>/` 提供。

## 输入契约

```
--module <id>
workflow context: --workspace <path> + --change-id <slug>（编排调用时必填；standalone 可无）
requirement_analysis.md（来自 requirement 阶段，包含原始需求 + 澄清记录 + 分类结果 + 需求内容清单；影响分析在本阶段 §1.8 做，requirement 阶段不做）
<需求>（来自 requirement；standalone 调用可直接提供）
注入：references/_shared/{kernel-conventions, artifact-contracts, design-conventions}
注入：design-protocol.md（本目录）、mermaid-flowchart.md（本目录）
注入：references/<module>/ 中 _manifest.phase_references.design 列出的文件
        （默认 architecture.md / api.md / data-structures.md / conventions.md）
可选注入：_manifest.behavior_root 下匹配需求域的 behavior spec
```

## 方法（绑定到 `design-protocol.md`，本目录）

本 skill 的设计方法由 `design-protocol.md`（本目录）定义，**必须按以下阶段顺序逐一执行**，每个阶段满足退出条件后才能进入下一阶段。**禁止跳过任何阶段。**

| 阶段 | 协议章节 | 核心动作 | 退出条件 |
|------|---------|---------|---------|
| **0** | 需求分类与澄清 | 分类 A/B/C/D → 逐项提问 → 拆分内容项 → 用户确认内容清单 | 内容清单确认 → 进阶段 1 |
| **1** | 代码探索与依赖分析 | Expert 查询 → 搜索清单 → 硬件定义门控 → 内容完整性检查 | 所有内容项搜索完成 → 进阶段 2 |
| **2** | 方案设计与对比 | 每内容项 2-3 方案对比 → 推荐方案 → 用户选择 | 用户选择方案 → 进阶段 3 |
| **3** | 增量确认 | 逐项确认：函数签名 → 硬件路径 → 数据结构 → 错误处理 → 并发控制 → 接口 → 兼容性 → **复用接口参数（必须用户回答）** | 所有确认通过 → 进阶段 4 |
| **4** | 生成设计文档 + delta spec | 步骤 4.1：按模板生成 `detailed_design.md`；步骤 4.2：先为每个内容项标注交互边界（单模块内部 / 跨模块/跨组件 / 无流程），再出图（单模块→Mermaid 活动图，先读 `mermaid-flowchart.md`；跨模块→**必须调用 `ub-puml --module <id>`** 生成时序图并嵌入 `@startuml`；无流程→显式标注）；步骤 4.3：函数逻辑用简单描述/伪代码（**禁止完整 C 代码**）；步骤 4.4：生成 `delta/<domain>/spec.md` | 文档无占位符 + **交互边界齐全** + **按边界图类型正确且跨模块已调 ub-puml** + 函数逻辑无完整 C 代码 → 进 STC 生成 |
| **STC** | STC 生成（硬关门） | 读取本目录 `stc-design.md`，基于设计文档生成系统测试用例（`run_stc.sh` + `verify_*.sh`） | STC 用例已生成 → 进阶段 5 |
| **5** | 自我审查 | Level 1 修正 / Level 2 回溯确认 | 审查通过 → 进阶段 6 |
| **6** | 用户批准与移交 | **HARD STOP**：展示设计 → 等待用户明确"确认" | 用户确认 → 移交 develop |

### 关键执行规则

1. **一次一问（阶段 0）**：每次只问用户一个问题，等待回复后再下一个
2. **硬件定义门控（阶段 1）**：涉及 opcode/寄存器但代码中未找到 → 立即停止，等用户确认
3. **复用接口参数确认（阶段 3 第 8 项）**：列出每个参数的类型和赋值来源，**必须由用户回答，agent 不得自问自答**
4. **禁止占位符（阶段 4）**：不得出现 "TBD"/"TODO"/"适当" 等词汇
5. **Level 2 回溯确认（阶段 5）**：前置阶段决策与代码矛盾时，报告用户（提供"理解偏差"和"方案遗漏"两种分析），等用户判断
6. **HARD STOP（阶段 6）**：产出设计文档和 delta spec 后，必须展示并等待用户明确回复"确认"/"同意"/"通过"，**不可未经确认就进入编码**
7. **STC 生成（阶段 STC，硬关门）**：阶段 4 产出设计文档后，必须读取本目录 `stc-design.md` 生成系统测试用例，**必须在 design-gate 之前完成**。顺序：阶段 4（生成设计文档）→ 阶段 STC（生成用例）→ 阶段 5（自我审查）→ 阶段 6（design-gate）。`test_timing: post-dev` 只控制 STC **执行**时机，不控制 STC **生成**时机。
8. **流程设计（阶段 4 步骤 4.2，必须执行）**：
   - 画图前：每个内容项必须标注交互边界（`单模块内部` | `跨模块/跨组件` | `无流程`）与参与方列表（判定规则见 `design-protocol.md` 步骤 4.2.0）。
   - `单模块内部`：读 `mermaid-flowchart.md`（本目录）后嵌入 Mermaid 活动图。
   - `跨模块/跨组件`：**必须调用 `ub-puml --module <id>` skill** 生成时序图并嵌入；不得手写时序图；不得仅用 Mermaid 代替。
   - `无流程`：显式标注「本内容项无流程设计」。
   - 完成证据以 design-protocol 阶段 4 退出条件为准；不满足不得进 STC / design-gate。
9. **函数逻辑描述（阶段 4 步骤 4.3，必须执行）**：简单函数用自然语言描述，复杂函数用伪代码（`if/else/for` + 自然语言混合）。**禁止可编译的完整 C 代码**（含类型声明、变量定义、完整语句）。

### 模块差异

- Expert skill 调用（阶段 1）：由 `_manifest` 或模块 `conventions.md` 声明使用的 expert skill
- 搜索范围和重点（阶段 1）：由模块 `code_roots` 和 `phase_references.design` 决定
- 方案模板（阶段 2）：模块 `reference/` 下的方案模板优先
- 确认项优先级（阶段 3）：模块 `conventions.md` 中的 hard-gate 覆盖通用优先级
- 设计文档模板（阶段 4）：模块声明时优先使用模块模板

## 使用边界

- **Use when**：feature、bugfix、optimization 需要设计或影响分析。
- **Not for**：直接生成实现；把不确定规范当成已确认事实。
- **灰例**：无架构改动时仍做架构影响评估，但可不产出新增架构设计。

## 子步骤（按 reference/_manifest 声明启用，覆盖通用并集）

本 skill 承载设计阶段**全部子步骤**；模块不需要的在 reference 标"不适用"即跳过：
- **需求影响分析**：影响文件/接口/兼容性/测试范围 + behavior Requirement/Scenario 或规范依据（章节号 / KABI）
- **架构设计**（条件性：涉及架构变更或用户态↔内核态交互时）：分层 / 模块划分 / 跨态交互
- **功能设计**：功能逻辑 / 算法 / 边界
- **接口设计**：内部/对外接口 / 参数 / 返回值
- **数据结构设计**：结构体 / 状态机 / 引用计数 + 错误处理 + 兼容性

> 各子步骤与五模块来源的映射见 `references/_shared/catalog.yaml` 的 `substeps` 词表（本 skill 不内嵌模块清单）。

## 输出契约

若存在 workflow context，本 skill 在返回前 MUST 按 `_shared/knowledge-lifecycle.md` 自动写 `design.completed`、`design.failed` 或 `design.blocked` 终态事件，并绑定本轮 `detailed_design.md`、delta 或门禁报告等真实 durable artifact。失败与后续修复共用 `correlation-id`；诊断只写已核实事实。不得询问是否学习，也不得直接修改正式 reference。

standalone 调用缺少 workflow context 时不得虚构 workspace/change-id；明确返回 `knowledge_capture: not_applicable`。

`detailed_design.md` + delta spec（`delta/<domain>/spec.md`，artifact 名可由 `_manifest.artifact_overrides` 重映射）。
当 `_manifest.execution_policy.enabled_substeps.develop` 包含 `task-breakdown` 时，同步产出 `tasks.md` 初版（结构化任务清单，每个任务映射到 design 项）。
`detailed_design.md` 必须包含"依赖函数"章节：列出所有已复用的现有接口、文件路径、参数赋值来源。
`detailed_design.md` 必须包含"KABI/ABI 支撑路径"章节：无支撑路径时显式写"无"；有路径时列出路径、用途、影响分析，并标注是否在当前 `code_roots` 内。

**输出文件结构**：
```
ub-workspace/changes/<change-id>/
├── requirement_analysis.md     ← 需求分析文档（requirement 阶段产出）
├── detailed_design.md          ← 详细设计文档
└── delta/
    └── <domain>/
        └── spec.md             ← delta spec（机读格式，archive_spec.py 可解析）
```

## 设计门禁（HARD STOP — 禁止跳过）

**产出 `detailed_design.md` 和 `delta/<domain>/spec.md` 后，必须执行以下门禁：**

1. 将设计文档和 delta spec 展示给用户
2. 展示前自检并附上 **流程设计检查表**（每个内容项一行）：

   | 内容项 | 交互边界 | 图类型 | 证据 |
   |--------|----------|--------|------|
   | … | 跨模块/跨组件 | PlantUML 时序 | 已调用 ub-puml；章节含 @startuml |
   | … | 单模块内部 | Mermaid 活动 | 含 ```mermaid |
   | … | 无流程 | — | 含「本内容项无流程设计」 |

   若存在「跨模块/跨组件」行但证据非 ub-puml 时序图 → **不得触发用户确认**，退回步骤 4.2。
3. 逐条确认关键设计决策（架构选择、接口复用、数据结构、新增数据说明、函数逻辑描述（简单描述/伪代码）、流程设计按边界：跨模块=时序图，单模块=活动图）
4. **等待用户明确回复"确认"或"同意"**
5. 用户确认后，才能进入 develop 阶段编码

**以下行为属于流程违规**：
- agent 自行回答"参数赋值来源是否都清晰？[是]"而不向用户确认
- 产出设计文档后未经展示就直接创建代码文件
- 将 Acceptance checklist 全绿等同于用户确认
- 在用户回复"确认"之前就开始写代码
- 跨模块/跨组件内容项仅有 Mermaid 活动图、或时序图未调用 ub-puml
- 未提供流程设计检查表即请求用户确认

## Acceptance（required 段不得空）

- [ ] 每条需求都映射到设计决策。
- [ ] 声明了 `behavior_root` 的模块，相关需求已引用具体 Requirement/Scenario；无匹配时标记为待补行为契约。
- [ ] 行为变更已产 delta spec（`delta/<domain>/spec.md`，机读格式）；无行为变更时已有 `IMPLEMENTATION-ONLY` 依据。
- [ ] 接口/数据结构/错误处理/兼容性/测试策略齐全。
- [ ] `detailed_design.md` 第 8.1 节"单元测试(LLT)策略"已填写：需测函数清单 / unsafe-stub 跳过路径（带依据）/ mock 策略 / 不可 mock 的 static inline；无新增可测函数时已显式标注。
- [ ] 函数逻辑按复杂度选择描述方式（简单函数简单描述，复杂函数伪代码），未写实现级 C 代码。
- [ ] 每个内容项的"新增数据说明"已列出所有新增结构体/字段/枚举/变量及用途；无新增时已显式标注"本内容项无新增数据"。
- [ ] 每个内容项已标注交互边界与参与方（或无流程标注）。
- [ ] `跨模块/跨组件` 内容项：已调用 `ub-puml`，设计中含 PlantUML 时序图（≥2 participant）；未以 Mermaid 单独代替。
- [ ] `单模块内部` 内容项：已含 Mermaid 活动图（语法见 mermaid-flowchart.md）。
- [ ] 流程设计检查表已在 design-gate 展示；用户确认前图类型无违规项。
- [ ] 不引入 reference 之外的模块臆测；不确定项标记为待澄清。
- [ ] 设计已搜索并复用现有接口，未重复设计已有功能；"依赖函数"章节已列出复用接口及参数来源。
- [ ] 复用接口所有参数赋值来源已确认，不确定的已向用户询问（`design-conventions.md` §2）。
- [ ] 非导出结构体符合设计规范：无 kabi_reserve / 无行尾注释（`design-conventions.md` §3）。
- [ ] 公共头文件已有结构体未被修改（`design-conventions.md` §4）。
- [ ] 所有设计决策已标注依据级别（已验证/推断/待确认）（`design-conventions.md` §7）。
- [ ] **用户已确认本设计**（design-gate HARD STOP 已执行，用户明确回复"确认"）。

## 零模块特有知识铁律

本 skill 正文**不得**出现任何模块专属名词（组件名/寄存器名/模块 id）；此类内容只能来自注入的 `references/<module>/`。

## Common Mistakes

- 未加载 `spec-protocol.md` 就写规范结论 → 标记待澄清并阻断 hard gate。
- 把”无架构改动”理解成无需影响分析 → 仍需记录评估证据。
- 未搜索现有接口就直接设计新接口 → 按 `design-conventions.md` §1 先搜索再设计。
- 复用接口参数来源未逐项确认就写入设计 → 每个参数标注来源（`design-conventions.md` §2）。
- 对已 EXPORT 的内核符号设计 wrapper → 直接调用，不套壳（`design-conventions.md` §6）。
- **产出设计后未经用户确认就进入编码** → 违反 design-gate HARD STOP，必须先展示设计并等待用户明确回复”确认”。
- **agent 自行回答参数确认问题**（如”参数赋值来源是否都清晰？[是]”）→ 必须由用户回答，agent 不得自问自答。
- **delta spec 写在错误位置或使用错误格式** → 必须是 `delta/<domain>/spec.md`，使用机读格式（`## ADDED` + `## Requirement:` + `### Scenario:` + GIVEN/WHEN/THEN）。
- **在设计文档中写实现级 C 代码** → 违反设计纪律：流程设计必须用图表表达（跨模块用时序图调 ub-puml，单模块内部用 Mermaid 活动图，见 mermaid-flowchart.md）；函数逻辑按复杂度选择简单描述或伪代码，禁止可编译的完整 C 代码。
- **未显式说明新增数据** → 每个内容项必须有"新增数据说明"小节，列出所有新增结构体/字段/枚举/变量及用途；无新增时显式标注"本内容项无新增数据"。
- **交互边界标错** → 含对端消息/双向交互却标「单模块内部」→ 必须按 design-protocol 4.2.0 重标并补 ub-puml 时序图。
- **图类型与边界不符** → 跨模块必须调用 ub-puml 出时序图；单模块用 Mermaid 活动图；禁止跨模块仅出活动图；禁止用手写 @startuml 绕过 ub-puml。
- **用「流程图已生成」糊弄退出条件** → 退出条件以边界分类 + 对应证据为准，不以「有一张图」为准。
- **未搜索总线 provider 侧代码** → 对于 auxiliary bus / platform bus 等设备驱动，阶段 1 必须搜索上游的设备注册代码（设备类型枚举、suffix 注册表、能力位检查），确认匹配名格式。跳过此项会导致设备匹配名错误，probe 永远不会被触发（详见 `design-protocol.md` §1.5）。
- **使用 `#include "../xxx/xxx.h"` 硬编码相对路径** → 跨模块依赖必须通过公共头文件路径（`include/ub/<module>/`），禁止 `../` 相对路径引用其他模块内部头文件。
- **跳过 STC 生成** → 阶段 4 产出设计文档后必须读取 `stc-design.md` 生成 STC 用例（阶段 STC），在 design-gate 之前完成。`test_timing: post-dev` 只控制 STC 执行时机，不控制生成时机。
