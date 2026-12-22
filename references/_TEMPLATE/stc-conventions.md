# <MODULE> STC Conventions

> ub-design skill 的 stc-design.md 协议在本模块的专属注入：模块表、ID 格式、
> 源码路径、debugfs/printk 提取、用例结构、校验规则。stc-design.md 原生驱动
> STC pipeline（analyst→collect→[P6]→generate→review + P1-P9）；本文件提供
> 本模块专属细节。新模块从本模板起步，逐节替换占位内容；本文件完成前，
> stc-design.md 的回退规则（从 test-conventions/code-paths/architecture 推导）
> 仍然可用。

## Applies-To
- stc-gen 阶段（design 子流程，develop 之前硬关门）

## 模块表（ID/名称/优先级/源文件）

| 模块ID | 名称 | 优先级 | 源文件 |
|---|---|---|---|
| <SUB> | <子模块名> | P0 | <source-files> |

（完整模块表从 architecture.md / components/*.md 提取；P0/P1/P2 分级）

## ID 格式
`<PREFIX>-<MODULE>-<test_point>-NNN`（regex：`^<PREFIX>-[A-Z]+-[a-z_]+-\d{3}$`）

## 优先级定义
- P0：核心路径（收发/生命周期/复位），全覆盖
- P1：次级功能，按需求覆盖
- P2：可观测性/边界，抽样

## 测试类型
functional / reliability / negative / observability（每 SD 至少 1 条 reliability）

## 文件路径约定
- 用例输出：`<module>-stc-output/`（json + xlsx + scripts/）
- 脚本：`scripts/{env.sh, run_stc.sh, verify_<case_id>.sh}`

## 常量
- 设备节点：`<device-node>`
- 模块加载：`<module-load-cmd>`
- 环境变量：`<env-vars>`

## 源码路径（collect 阶段 grep）
- `<code_roots>`（与 _manifest.yaml 的 code_roots 一致）
- debugfs 提取：`grep -rn "debugfs_create_" <code_roots>`
- printk 提取：`grep -rn "dev_\w\+(" <code_roots>`

## 关键接口（collect 提取）
- `<public-api-list>`（来自 api.md；collect 阶段交叉核对）

## 用例结构
`id/name/priority/risk_category/precondition/steps/verify_cmd/expected/recover/note`

## 验证规则
- A 类（安全）：verify_cmd 标准验证（debugfs/sysfs/lsmod）
- B 类（可能 panic）：verify_cmd 末尾必须 `echo ALIVE`
- verify_cmd 的 debugfs/printk 必须在 SD 中有记录（P2 交叉校验）

## 环境变量与拓扑
- 目标环境：<EVB/服务器 拓扑与登录方式>
- 环境变量：见 env.sh 模板

## 模块依赖关系
- <依赖模块与总线关系>（见 architecture.md）
