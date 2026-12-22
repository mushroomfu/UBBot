# Linux Kernel 通用编码纪律（跨模块共享）

> 共享层：所有 UB 模块通用，**不复制进**模块 reference。各阶段 skill 注入本文件。
> 本文件只放跨模块通用规则；模块特有约束放 `references/<module>/conventions.md`。

## Applies-To
- 阶段：develop / review
- 适用：所有 UB 模块

## Key-Rules
- C 语言，80 列，制表符缩进，`kernel-doc` 注释。
- commit message：`subsystem: short description`（subsystem 用模块自己的前缀，见模块 conventions）。
- AI 辅助开发的归因 trailer 必须遵循目标仓库和用户明确指定的政策；不得硬编码供应商名称或邮箱。
- 代码中禁止使用 `#include "../<dir>/<file>.h"` 硬编码相对路径引用其他模块的内部头文件。跨模块依赖必须通过公共头文件路径（`include/ub/<module>/`）。
- 错误处理 / 资源释放 / 并发原语遵 kernel 惯例。
- KABI/ABI 兼容：跨 openEuler 版本保留时遵守 reservation 规则（模块特有细节见 `references/<module>/conventions.md`）。
- **代码复用优先**：写新代码前先搜索本驱动内是否已有可复用 helper（`static`/`static inline`）；相同逻辑 ≥2 次出现 → 提取为函数或宏。
- **复用优先级**：`static inline`（简单操作）> `static` 函数（有分支）> macro（类型无关）。
- **禁止套壳（内核态）**：不对已 EXPORT 的内核符号写 thin wrapper/proxy 函数（详见 `design-conventions.md` §6）。

## Checks
- [ ] 风格（列宽/缩进/命名）合规。
- [ ] 无未释放资源 / 无明显并发缺陷。
- [ ] commit message 格式正确。
- [ ] 现有驱动内 helpers 已复用，未重复实现已有功能。
- [ ] 未对已 EXPORT 的内核符号写 thin wrapper。

## Pitfalls
- 把模块特有约束写进本共享文件 → 应放 `references/<module>/conventions.md`。
- 未搜索现有 helpers 就直接写新实现 → 在 Windows 本地主机使用 `rg` 搜索 `code_roots` 后再写代码。
- 把 compile-fix 当成功能实现 → 编译修复和功能实现是两个独立闭环。
