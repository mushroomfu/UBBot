# Dispatch Protocol

> ub-leader 的 dispatch 生命周期协议：参数预收集 → prompt 构造 → 契约值查表 → resume 与回退路由 → 返回判断。
> 对应 skills/ub-workflow/leader-stages.md 执行流程 step 2 的动作序列；门禁判定规则见 workflow-gates.md。
> 交互规则按 subagent 分类适用（见下表）。

## subagent 交互分类

| 类型 | subagent | 用户交互方式 | 规则落点 |
|------|----------|-------------|---------|
| 交互型 | ub-design | 流程门禁（requirement-clarify / design-gate）走"返回→leader→用户→resume"；执行中领域级确认按影响面分流（骨架方向→当场问；局部细节→建议默认值 + design-gate 确认） | 第四节参数表 ub-design 行；agents/ub-design.md 中途交互章节 |
| 执行型 | ub-develop / ub-ut / ub-verify | leader 预收集（主路径）+ question tool 当场批量问（兜底）；blocked 仅硬故障 | 第一节（预收集 / 兜底 / blocked）；第四节失败证据 resume |
| 审查型 | ub-review | 零用户交互：不向用户求证意图、不征求 waive；缺输入→finding/blocked；waive 归 review-gate | agents/ub-review.md L1 |

后续各节交互规则均以本表为准。

## 一、参数预收集与现场兜底（prompt 构造的前置步骤）

**适用范围**：仅执行型 subagent（ub-develop / ub-ut / ub-verify，见"subagent 交互分类"）。

**主路径：dispatch 前批量预收集**

| 阶段 | 预收集内容 | 时机 |
|------|-----------|------|
| develop | 必填：author（实名，写入 patch 签名）/ email / category。默认值确认：max-retries（默认 0 = 编译失败即阻断不自动修；>0 时由 develop 内部自动修复至多 N 轮，超出报告用户）/ build-mode（默认 fast 完整内核构建（`make all`，覆盖 built-in 与模块，不打包 RPM；仅既有 UB `.c` 文本修改可走 fast——由 fast_build_evidence.py 门禁判定，头文件/构建规则/增删改文件自动要求 full）；**`--mode full` 或 `--deploy` 时强制 full-build（全内核 RPM，部署前置）**；用户同时传 `--fast` 与 `--deploy`/`--mode full` 时 question 弹窗二选一：切 full-build 继续部署 / 保留 fast 放弃部署，不擅自决定）/ bugzilla（默认为占位 URL，写入 patch 头部社区元数据，开源提交前须替换为真实 issue；须确认用占位还是给真实值）/ cve（默认 NA，无 CVE 关联时保留，写入 patch 头部）/ assisted-by（AI 辅助开发时必填；唯一 AI 标签 `AGENT_NAME:MODEL_VERSION`）/ pre-review-strict（默认关；开启后 warning 升级为 error 阻断编译） | design-gate 通过后、dispatch ub-develop 前 |
| verify | deploy-target-ip / verify-modules / stc / ut（ut 由 Leader 另派 ub-ut）；部署计划确认（live 操作，能力 ≠ 运行授权，P0 规则）；RPM 来源核验（full-build 产物与本次 patch 对应，compile_report 记录 patch 指纹 ↔ RPM 清单；无对应 RPM → 阻断，不得使用来源不明的 RPM） | review 通过后、dispatch ub-verify 前 |

跳过规则：用户在原始请求中已显式传入的参数（如 `--max-retries 3 --author 张三`）不重复问。

**兜底：执行中现场收集（mid-flight question）**

预收集遗漏的参数、执行中才涌现的决策（如 kernel-dir、UT scaffold 缺失处理、compile-fix 是否继续、重启方式）→ subagent 用 question tool 现场批量收集（尽量合并成一次问，不逐项连环问），不因此 blocked 返回。

**blocked 仅用于硬故障**

环境不可达 / 工具链缺失 / 达重试上限 / 用户拒绝回答。blocked 返回不计入"失败证据 resume"预算（那是源码 bug / review blocking / STC 根因判定的专用额度）。

## 二、Dispatch Prompt 构造规则

核心原则：leader 只传必要参数，不指示 subagent 按什么执行——subagent 的行为由其 agent 描述（agents/<subagent>.md）+ skill（SKILL.md + protocol.md）共同定义，框架自动加载，leader 不覆盖、不重述、不增补。

### 必须包含的内容

dispatch prompt 包含以下 9 项，不多不少：

1. **角色声明**：`你是 {subagent name} subagent`
2. **输入参数**：module id、change-id、workspace、mode + 阶段特有参数（见第四节参数表）+ 环境事实（如有：source-tree / compile-host，取自原始需求声明）+ 双基线（仅 develop）：`change_base_commit`（change 级不可变基线：首次 dispatch develop 前由 `change_context.py init` 冻结一次并持久化到 workspace 的 `change-context.json`，**失败证据 resume 沿用该值，不得重新冻结**——patch 系列完整性基准）+ `attempt_start_commit`（轮次级基线：每次 dispatch/resume 前由 `change_context.py begin-attempt` 登记——本轮实际编辑源码的证据基准）
3. **当前 dispatch 轮次**：第一次 / 第二次 resume（附用户回答）/ 条件第三次 resume（仅 design-gate 未通过时触发，附修改指令）
4. **用户原始需求原文**（仅 ub-design 第一次 dispatch；不做有损改写，不做需求摘要，不做约束提取）
5. **执行指令**：`请执行当前阶段的工作`（中性指令，不引用 skill 名、不引用 agent 描述内容、不指示 subagent 按什么执行）
6. **write_set**：允许修改的路径范围，用 workspace 变量表达（如 design 阶段 `<{workspace}>/**（仅设计产物，不得修改源码）`；develop 阶段 `manifest.code_roots + <{workspace}>/**`）。subagent 不得越界写入。
7. **required_artifacts**：本阶段预期产物列表（从 skills/ub-workflow/leader-stages.md Dispatch 契约"产物检查"列提取）
8. **acceptance**：简明验收标准（如 design 阶段"详细设计文档存在且含 delta spec"；develop 阶段"implementation_notes.md 存在且 git diff 在 source-tree 仓库内且在 code_roots 范围内"）
9. **retry_budget**：本阶段最大 dispatch 轮次（默认 1；ub-design 为 3：第1次 + resume + 条件第3次）

对于 resume（第二次及之后），额外附上用户的回答 / 确认内容 / 修改指令（原文透传）。

### 禁止项（prompt 中不得出现）

1. **禁止指定 subagent 内部工作流步骤**：不告诉 subagent "读 manifest → 读源码 → 读 reference → 需求分析 → 第一次返回..."——这些由 subagent 的 skill 定义，leader 无权复述或重排
2. **禁止嵌入模块特有知识或设计约束**：不提取"关键设计约束"、不列出"opcode/service_type/寄存器值"——这些是 subagent 基于源码和 reference 自行得出的结论
3. **禁止在第一次 dispatch（requirement 阶段）要求 subagent 读源码**：ub-requirement 核心原则是"不碰代码"
4. **禁止指定返回格式**：返回格式由 agents/<subagent>.md 的"返回格式"章节定义
5. **禁止重复 subagent 的 agent 描述或 skill 已定义的内容**：不把 agent 描述中的"执行时加载"清单、skill 的工作流步骤、Acceptance 清单、Common Mistakes 等复制到 prompt 中。subagent 会自动按自己的 agent 描述加载 skill 并执行，leader 不在 prompt 中指示"加载什么 skill"或"按什么工作流执行"
6. **禁止在 prompt 中做需求解读或方案预设**：不替 subagent 做需求拆分、不预设设计方案、不判断"需要重点理解什么"。例外：环境事实（source-tree / compile-host）是输入参数而非需求语义，leader 必须提取并透传，不属于需求解读

> 契约字段（write_set / required_artifacts / acceptance / retry_budget）不属于"内部工作流步骤"或"agent 描述内容"——它们是 leader 对 subagent 的边界约束，subagent 必须遵守但不得据此推断内部执行方式。

### dispatch prompt 通用模板

```text
你是 {subagent} subagent，当前处于 {阶段} 阶段{，第 N 次 resume}。

### 输入参数
- module: {module id}
- change-id: {change-id}
- workspace: {workspace path}
- mode: {mode}
{阶段特有参数，见下表；无则省略此行}
{环境事实（如有）：source-tree: <源码树路径> / compile-host: <编译机地址>；原始需求未声明则省略}
{develop 阶段附加：change_base_commit: <change-context.json 已冻结值>（首次 dispatch 前由 leader 执行 change_context.py init 冻结；resume 取 workspace 已冻结值，不得重冻结）+ attempt_start_commit: <本次 dispatch 前 HEAD>（change_context.py begin-attempt 登记）}

### 契约
- write_set: {允许修改的路径范围，用 workspace 变量表达}
- required_artifacts: {预期产物列表}
- acceptance: {验收标准}
- retry_budget: {最大 dispatch 轮次，默认 1}

{ub-design 阶段额外附：用户原始需求原文（不做有损改写）}
{resume 时额外附：用户回答 / 确认 / 修改指令原文}

### 指令
请执行当前阶段的工作。
```

### 通用原则

- prompt 传必要参数 + 契约（write_set / required_artifacts / acceptance / retry_budget）+ 中性执行指令；不指定内部步骤、不嵌入模块知识、不指定返回格式、不复述 agent 描述或 skill 内容
- write_set 用 workspace 变量表达路径边界，不硬编码绝对路径；subagent 的行为由其 agent 描述 + skill 共同定义，框架自动加载，leader 不在 prompt 中指示"按什么执行"——只做"不干扰"

## 三、各阶段契约值

| 阶段 | write_set | required_artifacts | acceptance | retry_budget |
|------|-----------|-------------------|------------|-------------|
| ub-design | `<{workspace}>/**（仅设计产物，不得修改源码）` | requirement_analysis.md / detailed_design.md / delta spec / STC | 详细设计文档存在且含 delta spec | 3（第1次 + resume + 条件第3次） |
| ub-develop | `manifest.code_roots + <{workspace}>/**` | implementation_notes.md + patch/*.patch + patch_report.md + pre_review_report.md + compile_report.md（+ compile_fix_log.md 如触发） | implementation_notes.md 存在 + patch/*.patch 存在 + compile_report.md 含编译结果 + **双基线核验**：`git diff <attempt_start_commit> -- <code_roots>` 非空（本轮编辑证据；空 = 本轮未编辑源码，阻断）且 patch/*.patch 与 `git diff <change_base_commit> -- <code_roots>` 系列规范化 diff payload 一致（`change_context.py verify-series`；不一致 = 手写 patch 冒充或 resume 重冻结基线丢历史轮提交，阻断） | 1（首次实现）+ 失败证据 resume（源码 bug / review blocking / STC 失败根因判定，轮次上限见 workflow-gates.md） |
| ub-ut | `<{workspace}>/**` | test_report.md | test_report.md 存在且含执行结果 | 1 |
| ub-review | 无（只读，leader 依 report_body 持久化） | findings + report_body + knowledge_event（leader 落盘 module_review_report.md + 代写终态事件） | 返回含完整 report_body 与审查结论 + 前后源码快照对比一致（source_snapshot.py compare exit 0） | 1 |
| ub-verify | `<{workspace}>/**` | deploy_report.md + stc_exec_report.md | deploy_report.md 存在；--stc 启用时 stc_exec_report.md 也存在 | 1 |

## 四、Resume 与回退路由

### 各阶段参数与 resume 说明

| 阶段 | 特有参数 | resume | 额外附 |
|------|---------|--------|--------|
| ub-design 第1次 | 无 | — | 用户原始需求原文 |
| ub-design 第2次 | 无 | resume | 用户原始需求 + 用户对澄清问题的回答/内容清单确认 |
| ub-design 第3次（条件） | 无 | resume | design-gate 未通过：用户的修改指令 / 重新设计指令 |
| ub-develop | max-retries / build-mode / author / email / category / bugzilla / cve / assisted-by（dispatch 前预收集，见第一节）+ source-tree / compile-host（环境事实，原始需求声明时透传，见第二节）+ 双基线：change_base_commit（首次 dispatch 前经 `change_context.py init` 冻结到 workspace `change-context.json`；**resume 沿用已冻结值，不得重冻结**；source-tree 未知时由 ub-develop 现场获得后、编辑前补冻结，`--frozen-by ub-develop`）+ attempt_start_commit（每次 dispatch/resume 前经 `change_context.py begin-attempt --kind initial|test-fix|review-fix|stc-fix|re-develop` 登记；re-develop 用于 design_defect 回退 ub-design 重新通过 design-gate 后的新实现轮） | 单次 + 失败证据 resume | resume 时附：源码 bug 证据（test_report.md）/ review findings / STC 失败证据（stc_exec_report.md） |
| ub-ut | timing (pre-dev / post-dev / regression) | 单次 | — |
| ub-review | 无 | 单次 | — |
| ub-verify | deploy-target-ip / verify-modules / stc（dispatch 前预收集，见第一节） | 单次 | — |

> develop/test/review/verify 阶段不传用户原始需求——subagent 基于 workspace 中的前序产物工作。环境事实例外：原始需求中声明的 source-tree / compile-host 由 leader 提取后经 dispatch 输入参数透传，不视为原始需求透传。

### 失败证据 resume（leader → ub-develop）

不算首次 dispatch 轮次。test 发现源码 bug（附 source_bug 条目）/ review 有未修复 blocking findings（附 findings）/ verify STC 失败（附 stc_exec_report.md 失败证据）。ub-develop 收到后：源码 bug / review findings → 修代码 + 内部重跑 compile 子步骤；STC 失败 → 先做根因判定（实现未对齐设计 → 修复；设计有误 → 不改代码，返回 root_cause=design_defect + 证据，leader 回退 ub-design）。各回路轮次上限见 workflow-gates.md 失败回退表。

### compile-fix 闭环归属

compile 子步骤的 compile-fix loop 在 ub-develop subagent 内部闭环（--max-retries 控制，默认 0 = 不自动修复）；达上限仍失败时 ub-develop 在 summary 中报告未解决错误，leader 阻断并报告用户，leader 不参与 compile-fix 循环。

## 五、返回判断方式

leader 不依赖 subagent 自报的 status 字段，而是：

**对 edit: deny subagent（ub-review / ub-verify），检查次序是硬性的（R6-1）**：subagent 返回后**第一时间**执行第 3 条的后快照 capture + compare（源码完整性 L3 校验）；**只有 compare exit 0** 才允许按第 1 条落盘 leader 产物（module_review_report.md 与终态事件）；compare 非 0 → 本轮判定无效，**严禁落盘报告与事件**，直接要求重派。先落盘后比对会在 workspace 位于 source-tree 内时让新生成的报告文件（不在精确排除清单中）成为新增 untracked 条目，把完全只读的 reviewer 误判为越界改码。

1. **检查 artifacts**（L2 校验）：预期产物是否存在且内容完整（对照 skills/ub-workflow/leader-stages.md 的 Dispatch 契约"产物检查"列）。edit: deny subagent（ub-review）的产物按责任分离落盘（**时序：先通过第 3 条 L3 快照比对 exit 0，之后才落盘**；compare 失败时严禁落盘）：leader 依返回的 report_body 持久化 module_review_report.md，依 knowledge_event 载荷调 knowledge_capture.py 代写终态事件
2. **阅读 summary**：subagent 返回的自然语言总结，理解执行结果
3. **源码完整性校验**（L3 校验，在 source-tree 仓库内执行；路径取 dispatch 输入的环境事实，非工作流框架仓库）：
   - ub-develop（写码阶段）：git diff 变更是否在 code_roots 范围内
   - edit: deny 阶段（ub-review / ub-verify）：**dispatch 前后快照对比**代替"git diff 必须为空"——dispatch 前 `python skills/ub-workflow/scripts/source_snapshot.py capture --repo <source-tree> --out <workspace>/.integrity/snapshot-<stage>-before.json`，Leader 在派发前把 capture 返回的完整 `summary_digest` 保存在子代理不可写的调度上下文中；返回后**第一时间**再次 capture（`-after.json`）并 `compare --before <before.json> --after <after.json> --expected-before-digest <派发前保存的完整摘要>`（compare 通过后才允许落盘 leader 产物，见上方硬性次序）。exit 0（head/staged/unstaged/untracked/删除/内容摘要/暂存区 index blob 与全库 index 摘要/全库 tracked 文件工作区原始字节指纹完全一致）→ 未改码，**源码树既有未提交改动不误报**（对比的是一致性而非空；篡改暂存区但复原工作区文件同样会被捕获；LF↔CRLF 等对 git diff 不可见的规范化篡改会被原始字节指纹捕获；快照自身输出（`--out`）与对应 before/after 文件精确排除出 untracked 集合；任意 `.integrity/` 目录和其他 snapshot 命名文件不自动排除，workspace 位于 source-tree 内时前后快照互不误报，其他受控路径可用 `--exclude` 显式指定，可多次）；exit 1 → 视同越界改码：本轮结果无效、其 PASS 不接受，**严禁落盘 module_review_report.md 与终态事件**，review 必须更换另一位 reviewer 重新 dispatch
4. **综合判断**：根据以上信息 + workflow-gates.md 的门禁规则和失败回退表，决定继续推进 / 回退到某阶段 / 阻断并询问用户


verify 位于源码树内的 workspace 边界：dispatch 前确定 workspace，前后两次 capture
均追加同一个 `--verify-workspace <workspace>`。脚本仅按 catalog 精确排除
`deploy_report`、`stc_exec_report` 与 `knowledge_events` 三个未跟踪产物路径；
不会排除整个 workspace，tracked 文件仍全部检查，workspace 中新增或修改源码仍阻断。
快照记录排除策略，compare 要求双侧相同。verify 的执行回执由 Leader 在 compare
成功后使用 `verification_contract.py complete --generation <本轮 token>` 写入（begin 在前快照之前，记录其返回的 generation）；报告
之外的日志保存在源码树外；确需排除时，派发前固定精确的产物路径，不得扩宽到源码目录。

完整性信任边界：摘要不得在子代理返回后从 before 文件重新读取，也不得保存在子代理可写的 workspace 中充当可信锚点。Leader 使用可信安装副本的检查器。后快照前必须确认子代理及其后台写入任务全部结束；快照只证明两个观测点的一致性，不能替代操作系统写权限隔离，也不能检测两次观测之间改动后复原的行为。原生输入/RED 回执包含宿主文件模式，须在同一宿主环境验证；跨机迁移需重新执行验证。
