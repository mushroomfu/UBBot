# STC 生成协议（design 阶段硬关门）

> 本协议是 ub-design skill 的内置协议，由 ub-design subagent 在阶段 STC 读取执行（非独立 skill）。

本协议原生 owning STC 生成 pipeline：**analyst → collect → [P6 用户确认门] → generate → review**（+ fail loop max 5）。设计期硬关门——develop 之前必须 review PASS。一次调用跑完整流程（4 mode 为内置阶段，无 `--mode` 参数）；fail loop 内部处理。

**模块专属**（模块表、ID 格式、源码路径、debugfs/printk 提取规则、用例结构）优先由 `references/<module>/stc-conventions.md` 注入（**存在时**），本协议正文零模块名词。

**回退规则（该文件不存在时，禁止编造）**：从 `references/<module>/` 的 test-conventions.md + code-paths.md + architecture.md + components/*.md 推导模块表、源码路径与关键接口，并在 detailed_design 的 STC 段落显式标注"推导来源：`<文件清单>`"；模块表/优先级不确定时在 P6 用户确认门向用户求证，不得凭空生成模块 ID 或优先级。

STC 只验**外部可观测行为**（P7）：A 类（安全）标准 verify_cmd；B 类（可能 panic）仅验系统存活（`echo ALIVE`）。内部状态/指针/编译/注入归 ub-ut/CI。

## 输入契约

```
--module <id>
workflow context: --workspace <path> + --change-id <slug>（编排调用时必填；standalone 可无）
SRS/SD/FDD 设计文档（需求来源）
模块源码（collect 阶段 grep）
注入：references/<module>/stc-conventions.md（存在时；缺失时按上方回退规则推导）   # 模块表 + ID 格式 + 源码路径 + debugfs/printk 提取 + 用例结构
注入：references/_shared/{kernel-conventions, artifact-contracts}
```

## 核心原则（P1-P9，模块无关）

| # | 原则 |
|---|------|
| P1 | 可信周边：异常场景由模块自身发起（analyst 分析注入点） |
| P2 | 禁止捏造：debugfs/printk 必须在 SD 中有记录（generate+review 交叉校验） |
| P3 | 可靠性强制：每 SD 至少 1 条可靠性用例 |
| P4 | 严格评审：运行时用 grill-me + brainstorming |
| P5 | 可执行性：生成 run_stc.sh + 源码交叉校验（review: bash -n + 源码校验） |
| P6 | 用户确认：generate 前确认实现细节和验证手段（HARD STOP） |
| P7 | 分层边界：STC 仅外部可观测行为；内部状态/指针/编译/注入归 UT/CI |
| P8 | 不含编译测试：Kconfig/Makefile 归 CI |
| P9 | 风险分类：A 类（安全）标准 verify_cmd；B 类（可能 panic）仅验 ALIVE |

## Pipeline（内置阶段，一次调用跑完整流程）

### 1. analyst（需求分析）
- 加载 SRS/SD/FDD 作为需求来源。
- 分层对话收集：业务背景 → 功能 → 并发 → 性能 → 安全 → 约束。
- **P7 分层过滤**：排除内部状态验证（指针/state 位）、编译测试（Kconfig/Makefile）、需内核重编的注入（kzalloc 失败等）——归 UT/CI。
- **P8**：移除 KCONFIG/Makefile 类测试点。
- **P1 注入点分析**：列异常路径，标 `injection_required`（仅运行时可行的注入）。
- **P3 可靠性场景**：多 UE 并发、复位并发、资源竞争。
- brainstorming 探索测试点（P4）。
- 输出 `requirements.json`（测试点 + 注入点 + 覆盖缺口）。

### 2. collect（源码收集）
- 分析模块源码（路径见 stc-conventions 或回退推导结果），识别模块（模块表见 stc-conventions 或回退推导结果）。
- 提取公共函数、关键接口（同上）。
- **P2 提取 debugfs 路径**：`grep -rn "debugfs_create_" <source>`（路径同上）。
- **P2 提取 printk 关键字**：`grep -rn "dev_\w\+(" <source>`。
- 路径/关键字回写 SD 校验清单。
- 输出 `coverage_matrix.json` + `dependency_graph.json`。

### 3. P6 用户确认门（HARD STOP）
analyst + collect 完成后，generate 前，**强制暂停**向用户呈现：
1. 实现细节：测试点、注入点、覆盖缺口。
2. 验证手段：每测试点的 verify_cmd 思路、依赖 API/路径。
3. 待确认项：injection_required 场景、SD 缺少的路径。

用户确认/修改/驳回后进 generate。驳回回 analyst。

### 4. generate（用例生成）
- 读 `requirements.json`，解析模块和测试点。
- **P9 风险分类**：每测试点标 `risk_category`: A（安全，verify_cmd）或 B（可能 panic，仅 ALIVE）。
- **P2 SD 交叉校验**：verify_cmd 的 debugfs/printk 须在 SD 中记录，否则标 `UNVERIFIABLE_SOURCE`。
- 为每测试点生成用例（`id/name/priority/risk_category/precondition/steps/verify_cmd/expected/recover/note`）。**ID 格式见 stc-conventions（存在时）；缺失时按回退规则推导并在 P6 确认**。
- **P3 可靠性强制**：每 SD ≥ 1 条 reliability 用例（通常 B 类）。
- **P5 生成脚本**：A 类 `verify_<case_id>.sh`；B 类 `verify_<case_id>.sh`（末尾必须 `echo ALIVE`）。+ `env.sh` + `run_stc.sh`。
- 生成 Excel（openpyxl，双页：用例 + Summary；A 绿/B 红/P0 红粗）。
- grill-me 审查 P0 模块用例（P4）。
- 输出 json + xlsx + `generate_<name>_stc.py` + `scripts/`。

### 5. review（审查）
- 加载用例 + 需求 + SD。
- 结构验证、内容验证、覆盖率验证、一致性验证。
- **P9**：B 类 expected 须为"系统存活"，verify_cmd 须以 `echo ALIVE` 结尾。
- **P2**：标 UNVERIFIABLE 用例。
- **P3**：每 SD ≥ 1 条 reliability。
- **P5**：`bash -n` 语法检查 + 源码交叉校验（API/sysfs/debugfs）。
- grill-me 追问 FAIL 根因（P4）。
- 输出 `review_report.{json,md}` + `review_summary.txt`。

## Fail Loop（review FAIL → max 5 轮）
- 先读 `references/<module>/stc-validation.md`（存在时）逐条核对失败项属于哪类校验，再决定回退目标。
- 结构/内容问题 → 回 generate。
- 覆盖/可靠性问题 → 回 analyst。
- 一致性/可执行性问题 → 手动确认后回 generate。
- 超 5 轮 → 升级用户决策。

## 输出格式
```
<module>-stc-output/
├── <NAME>_STC_Testcases.json
├── <NAME>_STC_Testcases.xlsx
├── generate_<name>_stc.py
├── requirements.json
├── review_report.{json,md} + review_summary.txt
├── scripts/{env.sh, run_stc.sh, verify_<case_id>.sh}
└── stc_logs/
```
ID 格式、`<NAME>`、模块表、源码路径、用例结构细节见 `references/<module>/stc-conventions.md`（存在时；缺失时按文件头回退规则推导并标注来源）。

若存在 workflow context，ub-design subagent 在返回前 MUST 按 `_shared/knowledge-lifecycle.md` 自动写 `stc.completed`、`stc.failed` 或 `stc.blocked` 终态事件，并绑定生成用例、脚本和审查报告。失败与 fail loop 共用 `correlation-id` 和 `attempt`；诊断只写已核实事实。不得询问是否学习，也不得直接修改正式 reference。

ub-design standalone 调用缺少 workflow context 时不得虚构 workspace/change-id；明确返回 `knowledge_capture: not_applicable`。

## 风险分类（P9）
- **A 类（安全，无 panic 风险）**：verify_cmd 标准验证（debugfs/lsmod/sysfs 等）；expected 描述预期结果。
- **B 类（可能 panic）**：verify_cmd 末尾**必须** `echo ALIVE`（唯一判定）；expected 只描述存活条件；recover 可空（失败时系统可能已不可用）。判定：ALIVE→PASS；挂死/panic→FAIL（人工/JTAG）。

## 使用边界
- **Use when**：design 阶段生成 STC（develop 之前硬关门）。
- **Not for**：UT（ub-ut）、编译验证（CI）、内部状态测试（UT）。
- stc-exec（部署后执行 STC）预留，后续纳入。

## Common Mistakes
- 跳过 P6 用户确认门直接 generate → 必须生成前确认。
- B 类用例 verify_cmd 没以 `echo ALIVE` 结尾 → B 类唯一判定。
- STC 测内部状态/指针/编译 → 越界（P7），归 UT/CI。
- debugfs/printk 未在 SD 记录就写进 verify_cmd → P2 捏造，须交叉校验。
- 每 SD 无可靠性用例 → P3 强制。
