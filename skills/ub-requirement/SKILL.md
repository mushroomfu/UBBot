---
name: ub-requirement
description: |
  Use when: 需求分析阶段（ub-design subagent 第一次 dispatch 时加载）。需要产出 requirement_analysis.md。
  Not for: 代码探索/影响分析/规范依据匹配（归 ub-design）；编码/编译/测试/审查。
  Output: requirement_analysis.md（四段：原始需求/澄清记录/分类结果/内容清单）。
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

# ub-requirement — 需求分析方法

`requirement` 语义阶段执行 skill。对任意 UB 模块用同一套需求分析方法，模块差异由 `references/<module>/` 提供。

**核心原则**：需求分析阶段不碰代码（不 grep/rg/读 .c/.h 源码文件），不问代码级问题（opcode 值/寄存器地址/宏定义/函数签名），不做影响分析（归 ub-design 的"需求影响分析"子步骤），不做规范依据匹配（同前）。

## 输入契约

```
--module <id>
用户原始需求原文（不做有损改写）
注入：references/<module>/ phase_references.requirement 列出的文件（概念级 reference，非源码）
     （manifest 必须声明 phase_references.requirement；lint 强制校验）
manifest.execution_policy.enabled_substeps.requirement
workflow context: --workspace <path> + --change-id <slug>（编排调用时必填；standalone 可无）
```

## 执行时加载

- 本 SKILL.md
- references/_shared/knowledge-lifecycle.md（若存在 workflow context，用于 retrieve-learning）

## 7 步需求分析方法

### 步骤 1：原文存档

保留用户原始需求原文，不做有损改写。将原文存入 `requirement_analysis.md`（草案态，文档顶部标注"状态: 草案（待用户回答 N 个澄清问题）"）；定稿时状态行改为"状态: 定稿"。

### 步骤 2：概念级 reference 加载

加载 `phase_references.requirement` 列出的 reference 文件（架构文档、API 文档、数据结构文档等概念级 reference，**非源码文件**）。

### 步骤 3：A/B/C/D 需求分类

根据需求特征进行分类：

| 分类 | 特征 | 说明 |
|------|------|------|
| A | 新增功能，无既有实现参考 | 全新功能开发 |
| B | 扩展既有功能 | 在现有基础上增加新能力 |
| C | 修改既有行为 | 改变现有功能行为 |
| D | Bug 修复 | 修复现有问题 |

### 步骤 4：需求级澄清（识别问题 + 附建议默认值）
识别所有需求级未明确项。每个问题**必须附建议默认值**（基于需求原文推断 + 概念级 reference），供用户快速确认或修正。**只问用户能回答的需求级问题**：

- 需求目标：要实现什么功能/解决什么问题
- 涉及模块：影响哪些 UB 模块
- 用户场景：在什么场景下使用
- 约束条件：性能/兼容性/安全性要求

**禁止问代码级问题**（opcode 值/寄存器地址/宏定义/函数签名）——这些归 ub-design 阶段。
若需求原文已充分明确某维度，该维度不需提问（显式标注"需求原文已明确"）。

### 步骤 5：内容清单草案（基于建议默认值预拆分）
将需求按建议默认值预拆分为内容项草案（content items draft）。每个内容项应有：
- 明确的功能描述
- 可独立设计/实现的边界
- 可独立测试的验证点

草案中标注哪些内容项依赖用户对澄清问题的回答（若回答改变则草案需调整）。

### 步骤 6：一次性返回（澄清问题 + 内容清单草案）
将"澄清问题(带建议默认值) + 内容清单草案"一次性返回给 leader，由 leader 转达用户。
用户一次性回答所有问题 + 确认/修正内容清单草案。
**不再单独走 requirement-gate 展示定稿文档**——用户回答+确认草案即完成需求边界确认。
返回前将澄清问题 + 建议默认值 + 分类 + 内容清单草案落盘到 `requirement_analysis.md`（草案态，含状态行）——会话中断时 leader 可凭文件恢复问题列表重新展示给用户。

### 步骤 7：按用户回答定稿 requirement_analysis.md
收到用户回答后（通过 resume），按回答定稿 `requirement_analysis.md`（更新已落盘的草案：状态行改为"状态: 定稿"），包含以下四段：

1. **原始需求**：用户需求原文（不做有损改写）
2. **澄清记录**：问答记录 + 确认的需求边界
3. **分类结果**：A/B/C/D 分类 + 分类依据
4. **内容清单**：定稿后的内容项列表（按用户确认/修正）

定稿后直接继续进入 design 阶段（不停等 requirement-gate）。

## 输出契约

`requirement_analysis.md`（位于 workspace 或 `ub-workspace/changes/<change-id>/`）

若存在 workflow context：
- 开始时按 references/_shared/knowledge-lifecycle.md 执行 retrieve-learning（读取 .knowledge/retrieved.json 作为 advisory context）
- 返回前写 requirement 终态事件（requirement.completed/blocked），绑定 requirement_analysis.md

standalone 调用缺少 workflow context 时返回 `knowledge_capture: not_applicable`。

## 与 ub-design 阶段的边界

本 skill 回答"要做什么"，ub-design 阶段 0 回答"怎么拆分设计内容项"。

- 本阶段：需求层面澄清（做什么、为什么、范围边界）
- ub-design 阶段 0：设计层面分类（A/B/C/D 需求分类）和内容项拆分
- 本阶段不做影响分析（归 ub-design 的"需求影响分析"子步骤）
- 本阶段不做规范依据匹配（归 ub-design 的"需求影响分析"子步骤中的 behavior/规范依据部分）

两者不重复——`requirement_analysis.md` 是 ub-design 的输入。

## Acceptance

- [ ] 原始需求原文已存档（无有损改写）
- [ ] 草案已落盘 requirement_analysis.md（状态行标注草案，含澄清问题 + 建议默认值 + 分类 + 内容清单草案）
- [ ] A/B/C/D 分类已完成
- [ ] 需求级澄清问题已识别且每项附建议默认值（或显式标注"需求原文已明确"）
- [ ] 内容清单草案已基于建议默认值预拆分
- [ ] 澄清问题 + 内容清单草案已一次性返回（等用户回答+确认）
- [ ] 收到用户回答后定稿 requirement_analysis.md（四段完整）
- [ ] 定稿后直接进入 design 阶段（不停等 requirement-gate）

## Common Mistakes

- 跳过需求澄清直接设计 → 必须先识别澄清问题 + 预拆分内容清单草案
- 澄清问题不附建议默认值 → 每个问题必须附建议值，供用户快速确认
- 分两次问用户（先问题后确认草案） → 必须一次性返回澄清问题+内容清单草案
- 对需求做有损改写 → 原文透传
- 问代码级问题（opcode/寄存器/宏定义） → 这些归 ub-design
- 做影响分析 → 归 ub-design 的"需求影响分析"子步骤
- 做规范依据匹配 → 归 ub-design 的"需求影响分析"子步骤
- 不产出 requirement_analysis.md → design 阶段以此文档为输入
