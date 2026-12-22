# <Module> Architecture

## Applies-To
- 语义阶段/子步骤：requirement.domain-knowledge / design.architecture
- 任务类型：feature / bugfix / optimization

## Load-When
- 用户提到 <模块关键词/子组件>
- 影响分析触及 <code_roots 下文件>

## Key-Rules
- 整体架构：<分层 / 模块划分 / 数据流>
- 关键路径：<如初始化时序 / 探测流程 / 命令下发路径>
- 新增能力的架构约束：<在哪注册 / 走哪条路径>

## Required-Checks
- [ ] 架构变更是否影响跨态（用户态↔内核态）接口
- [ ] 是否需要走 KABI/ABI reservation（见 conventions.md）

## Pitfalls
- <常见架构误区 + 规避>

## Examples
- <架构图 / 关键路径 ASCII 或代码片段>
