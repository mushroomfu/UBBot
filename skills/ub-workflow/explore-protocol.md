# Explore Protocol

> 共享层：explore mode 的扩展协议。当需求不清晰或不确定模块影响面时，通过代码图谱辅助探索，收敛方向后 promote 到正式 requirement。

## Applies-To
- 阶段：explore（横切，不进主干 artifact 链）
- 适用：所有 UB 模块

## 触发条件

explore mode 在以下场景启用 codegraph 辅助：
1. 用户对模块代码结构不熟悉
2. 需求涉及跨 code_roots 的变更
3. 需要评估变更对调用链的影响面
4. 用户显式要求代码图谱分析

## CodeGraph 集成

`@colbymchenry/codegraph` 提供：
| 命令 | 用途 | explore 场景 |
|------|------|-------------|
| `codegraph index` | 索引内核源码树 | 初始化探索环境 |
| `codegraph files` | 文件结构树 | 了解模块代码布局 |
| `codegraph query <sym>` | 搜索符号 | 查找关键函数/结构体 |
| `codegraph callers <sym>` | 查找调用者 | 追踪调用链 |
| `codegraph callees <sym>` | 查找被调用 | 理解内部依赖 |
| `codegraph impact <sym>` | 影响面分析 | 评估变更范围 |
| `codegraph serve --mcp` | MCP server 模式 | AI 实时代码探索 |

## 使用方式

### 方式 1：MCP Server（推荐）
```bash
# 在内核源码根目录启动 codegraph MCP server
codegraph index kernel/
codegraph serve --mcp --path kernel/
# AI agent 通过 MCP 工具实时查询代码图谱
```

### 方式 2：脚本辅助
```bash
python -B scripts/codegraph_explore.py \
  --module <module> \
  --manifest references/<module>/_manifest.yaml \
  --symbols "<symbol_a>" "<symbol_b>" \
  --output exploration_notes.md
```

## 产物

`exploration_notes.md` 扩展结构：
```markdown
# Exploration Notes: <topic>

## Domain Exploration
<!-- 手动或 AI 生成的探索笔记 -->

## Code Structure (codegraph)
<!-- 由 codegraph_explore.py 自动生成 -->
<!-- 包含文件结构、符号分析、调用链 -->
```

## 约束（不变）

- explore 不得产出源码、patch 或主干 artifact
- 代码图谱只是辅助工具，不能替代 `references/` 领域知识
- explore 结束后必须 promote 到 requirement → 重走完整主干
- MCP server 是只读的，不写代码

## Pitfalls

- 把 codegraph 输出的调用链当成完整设计 → 代码图谱只反映"是什么"，不反映"应该是什么"（behavior spec 负责"应该"）
- 在 explore mode 产出伪设计文档 → 设计必须在 design 阶段产出，受 design-gate 约束
- 索引过期的代码图谱 → 代码变更后需 `codegraph sync`
