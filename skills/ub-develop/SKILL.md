---
name: ub-develop
description: |
  Use when: 已有显式 `--module <id>` 和已确认详细设计，需要在 `code_roots` 内实现代码。
  Not for: 猜测模块规则、越出 `code_roots`、绕过 `test` 或 `compile`。
  Output: 源码变更 + `implementation_notes.md`。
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

# ub-develop — 通用代码开发

`develop` 语义阶段执行 skill。对任意 UB 模块用**同一套开发方法**，模块代码路径/约定由 reference 提供。

## 输入契约

```
--module <id>
workflow context: --workspace <path> + --change-id <slug>（编排调用时必填；standalone 可无）
detailed_design.md（来自 design，已确认）
注入：references/_shared/kernel-conventions
注入：references/<module>/ 中 _manifest.phase_references.develop 列出的文件
        （默认 code-paths.md / api.md / conventions.md）
manifest.code_roots          # 代码落地的目录范围
source-tree <PATH>           # 源码树路径（环境事实，来自 dispatch 输入）；code_roots 相对此根，编辑基准与 git diff / L3 校验的执行仓库
change_base_commit <SHA>     # change 级不可变基线（首次 dispatch 前冻结到 workspace change-context.json，resume 沿用不得重冻结；缺失且 source-tree 已知时开始编辑前经 change_context.py init 补冻结）；patch 系列导出与一致性基准
attempt_start_commit <SHA>   # 本轮起点（每次 dispatch/resume 前经 change_context.py begin-attempt 登记）；本轮编辑证据基准
```

## 方法（模块无关）

1. **代码复用检查（写代码前必做）** — 按 `_shared/kernel-conventions.md` 代码复用优先规则，在 `code_roots` 内搜索是否已有可复用的 `static`/`static inline` helper。通用操作（参数校验、状态检查、资源分配/释放、错误路径清理、设备命令提交）优先调用已有接口，不重复实现。搜索方法（Windows 本地主机）：`rg -n -g '*.c' -g '*.h' "关键词" <code_roots>`。
2. 按 `detailed_design.md` 逐项实现，变更落在 `code_roots` 内（相对 source-tree 根；直接在 source-tree 仓库上修改，不另行创建快照/副本）。**必须用 Edit/Write 工具直接操作 source-tree 下的 `.c`/`.h` 文件**——patch 是后续 `git format-patch` 的产物，严禁跳过源码编辑直接手写 `patch/*.patch` 文件。本轮实现证据以 attempt_start_commit 为基准核验：`git diff <attempt_start_commit> -- <code_roots>` 非空（裸 `git diff` / `git diff HEAD` 不作数——无法区分本轮变更与历史提交，且漏暂存变更）。
3. 遵守 `_shared/kernel-conventions.md`（Linux kernel 通用编码纪律）+ `references/<module>/conventions.md`（模块特有约定）。
4. 每个变更显式携带前序产物上下文（设计决策 → 代码位置）。
5. 本 skill 承载 develop 阶段第一步（代码实现）。patch 生成 + pre-review + 编译验证 + compile-fix 是 develop 阶段后续子步骤，由 ub-develop subagent 在实现完成后按序加载 ub-patch / ub-compile skill 执行（单次 dispatch 内部串行四步），不在本 skill 内重复执行。TDD 模块的 RED 已在开发前执行。

## 使用边界

- **Use when**：设计已确认，进入 GREEN/REFACTOR 或普通实现。
- **Not for**：尚未完成 RED 的 TDD 需求；未确认设计就直接编码。
- **灰例**：修复 review finding 时仍走本 skill（失败证据 resume），随后必须回跑 develop 的 compile 子步骤 → `test`。

## 子步骤（覆盖通用并集）

本 skill 承载开发阶段**全部子步骤**；模块不需要的在 reference 标"不适用"即跳过：
- **代码实现**：按设计写代码、遵编码约定（必做）
- **spec/寄存器辅助**：按 spec 生成寄存器访问/解析（reference 提供方法，不适用则跳过）
- **代码格式化**：按模块风格格式化（reference 声明，不适用则跳过）

> 子步骤与五模块来源映射见 `references/_shared/catalog.yaml` 的 `substeps` 词表。

## 输出契约

若存在 workflow context，本 skill 在返回前 MUST 按 `_shared/knowledge-lifecycle.md` 自动写 `develop.completed`、`develop.failed` 或 `develop.blocked` 终态事件，并绑定 `implementation_notes.md` 或失败报告等真实 durable artifact。失败与后续修复共用 `correlation-id`；诊断只写已核实事实。不得询问是否学习，也不得直接修改正式 reference。

standalone 调用缺少 workflow context 时不得虚构 workspace/change-id；明确返回 `knowledge_capture: not_applicable`。

- 源码变更（落在 `code_roots`）。
- `implementation_notes.md`：改了哪些文件、对应哪条设计、关键决策。
- patch/compile 产物（`patch/*.patch`、`patch_report.md`、`pre_review_report.md`、`compile_report.md`，由后续子步骤产出，输出契约见 ub-patch / ub-compile skill）。

## Acceptance

- [ ] 代码对齐设计，无未映射的设计项。
- [ ] 遵守 _shared + 模块 conventions。
- [ ] 变更范围不越出 `code_roots`。
- [ ] 已搜索 code_roots 内现有 helpers，未重复实现已有功能。
- [ ] 未对已 EXPORT 的内核符号写 thin wrapper（`_shared/design-conventions.md` §6）。
- [ ] `git diff <attempt_start_commit> -- <code_roots>` 非空（本轮起点为基准；直接编辑了源码文件，未跳过编辑手写 patch）。

## 零模块特有知识铁律

本 skill 正文不含任何模块名词；编码约定/代码路径全部来自注入 reference。

## Common Mistakes

- 修改 `code_roots` 外文件却不升级设计 → 先回 `design` 更新影响范围。
- 把编译结果当作本步骤完成证据 → 测试属于 `test` 门禁；patch+pre-review+compile+compile-fix 是 develop 阶段子步骤，由后续加载的 ub-patch/ub-compile skill 执行（实现未完成时不得提前进入）。
- 未搜索现有 helpers 就直接写新实现 → 先使用 `rg` 搜索 `code_roots` 再写代码。
- 对已 EXPORT 的内核符号写 thin wrapper → 直接调用原接口，不套壳。
- 变更写入工作流框架仓库或自建快照目录而非 source-tree 仓库 → code_roots 相对 source-tree；直接修改用户源码树
- **跳过源码编辑直接手写 `patch/*.patch`** → patch 必须是 `git format-patch <change_base_commit>` 范围的产物且与该范围系列规范化 diff payload 一致（change_context.py verify-series）；范围校验不通过时 patch 生成阻断，不得用手写 patch 代替源码编辑
