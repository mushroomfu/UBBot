---
name: ub-stc-exec
description: |
  Use when: verify 阶段第二步（ub-verify subagent 加载）。部署后在目标环境执行 STC 用例。
  Not for: patch 生成（归 ub-develop 的 compile 子步骤）；代码审查（归 ub-review）；UT 生成（归 ub-ut）；失败根因判定（归 ub-develop）。
  Output: stc_exec_report.md（用例执行结果 total/passed/failed + 失败证据，不判定根因归属）。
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

# ub-stc-exec — STC 执行

部署后验证 skill：在目标环境上执行 design 阶段生成的 STC 用例（`run_stc.sh` + `verify_*.sh`）。

**本 skill 只报事实，不判根因**：STC 用例失败时，`stc_exec_report.md` 只记录失败证据（用例 ID / 现象 / ALIVE 结果 / 日志 / 环境）；"实现未对齐设计"还是"设计本身有误"的判定归 **ub-develop subagent**（resume 时做根因分析），本 skill 不得预设结论。

## 输入契约

```
--module <id>
--deploy-target-ip <IP>        # 已部署的目标环境 IP
patch/*.patch                   # 已部署的 patch（来自 develop 的 compile 子步骤）
STC 用例文件                     # 来自 design 阶段 stc-gen（run_stc.sh + verify_*.sh）
manifest.remote.deploy          # 部署配置
workflow context: --workspace <path> + --change-id <slug>（编排调用时必填；standalone 可无）
```

## 执行时加载

- 本 SKILL.md
- references/_shared/knowledge-lifecycle.md（若存在 workflow context）

## 执行步骤

1. SSH 连接到目标环境（--deploy-target-ip）
2. 执行 `run_stc.sh` 运行全部 STC 用例
3. 逐用例执行 `verify_*.sh` 脚本：
   - A 类用例（安全）：标准 verify_cmd 验证（debugfs/lsmod/sysfs 等）
   - B 类用例（可能 panic）：末尾 `echo ALIVE` 检查存活
4. 收集执行结果
5. 生成 stc_exec_report.md

### STC 失败处理协议（铁律 — 不可跳过任何阶段）

STC 用例执行失败时，本 skill **只产出失败证据，不判定根因**。根因判定与回退由 leader resume **ub-develop** 执行（ub-develop 同时掌握设计与实现上下文，是判定"实现未对齐设计"还是"设计本身有误"的合适个体）：

```
stc-exec FAIL
  → stc_exec_report.md 记录失败证据（用例 ID / 现象 / ALIVE 结果 / 日志 / 环境）
  → leader resume ub-develop（附失败证据）
  → ub-develop 对照 detailed_design.md + delta spec + STC 用例逐条根因分析：
      ├─ 实现未对齐设计 → ub-develop 修代码 → 内部重跑 compile 子步骤
      │    → leader 推进 test → review → verify → stc-exec（重新执行）
      ├─ 设计有误 / STC 预期错误 → ub-develop 不改代码，
      │    summary 报设计缺陷 + 证据 → leader 回退 ub-design（resume + design-gate HARD STOP）
      └─ 连续 3 轮未收敛 → 停下升级给用户
```

**回路一：实现未对齐设计（由 ub-develop 判定并修复）**

条件：设计文档正确，但代码未完全按设计实现。ub-develop 修代码后内部重跑 compile 子步骤（重新 patch + pre-review + 编译），再回 test → review → verify 复测。

**回路二：设计有误（由 ub-develop 判定，回 design 修正）**

条件：代码已按设计实现，但设计本身有问题（如接口理解错误、约束遗漏、STC 预期错误）。ub-develop 不改代码，summary 携带设计缺陷证据返回；leader 回退 ub-design resume，design 修改后**必须重新走 design-gate**（HARD STOP），再重跑 develop → test → review → verify → stc-exec。

### 铁律表

| # | 规则 |
|---|------|
| 1 | stc-exec 失败后**只报失败证据**（用例 ID / 现象 / ALIVE 结果 / 日志 / 环境），不判定根因归属、不建议回路 |
| 2 | 根因判定一律由 leader resume ub-develop 执行（对照设计 + 实现做根因分析）；verify→develop 修复回路 **≤3 轮**，未收敛停下升级用户 |
| 3 | 回路二中 design 修改后**必须重新走 design-gate**，等待用户明确确认 |
| 4 | **禁止跳过中间阶段**：不能从 stc-exec 直接判定后跳回 design（跳过 develop 根因分析），也不能从 design 直接跳到 stc-exec（跳过 develop/review/verify） |
| 5 | **禁止静默修复**：任何回路中的修改都必须更新对应的 delta spec、design doc 或 review 报告 |

## 输出契约

`stc_exec_report.md`：用例执行结果（total/passed/failed/skipped）+ 每个失败用例的失败证据（现象、ALIVE 结果、日志摘录、环境信息）。

若存在 workflow context，返回前按 references/_shared/knowledge-lifecycle.md 写终态事件。

## Acceptance

- [ ] 全部 required STC 用例已执行
- [ ] A 类用例结果已记录
- [ ] B 类用例 ALIVE 检查已执行
- [ ] 失败用例有完整失败证据（现象 / 日志 / 环境）；未判定根因归属

## Common Mistakes

- 跳过 B 类用例的 ALIVE 检查 → B 类用例末尾必须 echo ALIVE
- 失败后直接修代码而不走完整回路 → 必须由 ub-develop 判定根因后按对应回路处理
- 在 stc_exec_report.md 中判定"实现问题"或"设计问题" → 越权；本 skill 只报事实证据，根因判定归 ub-develop
