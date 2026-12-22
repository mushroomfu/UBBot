# UBASE/UNIC Conventions

> 共享 kernel 纪律见 `_shared/kernel-conventions.md`；本文件只放模块特有约定。

## Applies-To
- 语义阶段/子步骤：requirement.spec-basis / develop / review / **design**
- 任务类型：全部

## Key-Rules
- UBASE 公共能力使用 `ubase_` 前缀；UNIC 网络层使用 `unic_` 前缀。
- firmware 交互走既有 cmdq、ctrlq 或 mailbox 封装，不复制硬件路径。
- 正式实现由代码编写链完成；review 只报告问题，修复回到实现链。
- review-fix 与 compile-fix 是两个独立闭环；编译修复后必须重新生成并验证 patch。
- commit 前缀按目标子系统选择，例如 `net: unic: ...` 或 `ub: ubase: ...`。

### 编码约定
- **同类型变量合并声明**：同一类型的多个局部变量合并为一行声明（如 `u32 i, j, count;` / `int ret, err;`），而非分行单独声明。
  - 例外 1：变量初始化表达式差异较大或需要按倒三角规则精确控制行长时，可拆分
  - 例外 2：指针变量与普通变量不合并（`struct ubase_dev *udev, *pdev;` 可合并；`int *p, ret;` 不可合并）
- **驱动内 helpers 搜索**：通用操作（cmd buffer 填充、DMA mapping、错误路径清理、状态标志操作、ethtool 参数校验、cmdq 发送/接收模式）优先搜索 ubase/unic 内已有的 `static`/`static inline` helpers

### 接口设计约束
- **cmdq in/out 结构体规则**：查询类 cmdq 的 in 和 out 结构体必须相同；out 中未使用字段标注 reserved，不能删除或重命名；新增字段时考虑向后兼容
- **资源规格校验**：涉及 jfs/jfr/jfc/rc 等资源管理的设计时，资源的**最大值**、**最小值**、**默认值**、**特殊值**（对齐要求、保留值、边界条件）必须由用户明确确认，agent 不得自行推断或猜测

## Hard-Gates（阻断性，不满足不得进下一阶段）
- [ ] 涉及 kernel API、ethtool、netdev ops、opcode、cmdq、mailbox 或 firmware 契约时，设计已获用户确认
- [ ] 未确认的硬件定义、字段语义、opcode 或寄存器数值不得进入实现
- [ ] 用户未确认 LLT 远程配置前，不执行 SSH 编译
- [ ] 涉及 jfs/jfr/jfc/rc 等资源管理时，max/min/default/special 已由用户明确确认

## Required-Checks（审查项）
- [ ] 错误处理和资源释放完整
- [ ] register/unregister、init/uninit、alloc/free 对称
- [ ] ABI/KABI 影响已评估
- [ ] 同类型局部变量已合并声明（例外条件满足）
- [ ] 驱动内可复用 helpers 已优先使用，未重复实现已有功能
- [ ] cmdq in/out 结构体一致（查询类），out reserved 字段已标注

### auxiliary bus 子驱动设计约定

**搜索范围**（阶段 1）：开发新的 auxiliary bus 子驱动时，**必须横向对比所有同总线驱动**（cdma、unic、udma、ubaseproxy 等），不能只看一个参考实现。不同驱动的同名接口使用方式可能存在关键差异。

**设备状态枚举**：必须包含 `INVALID` = 0 作为第一项。示例：

```c
enum example_dev_state {
    EXAMPLE_STATE_INVALID,    /* 0 — 必须存在 */
    EXAMPLE_STATE_INITED,
    EXAMPLE_STATE_REMOVING,
    EXAMPLE_STATE_DISABLED,
};
```

**故障事件定义**：probe/remove 关键路径必须调用 `ubase_adev_fault_log()`。event_id 格式：高 8 位 = 模块 ID，低 24 位 = 事件类型。

```c
#define EXAMPLE_FAULT_MODULE_ID    0x7f   /* 示例值，实际值必须确认无冲突 */

#define EXAMPLE_FAULT_EVENT_ID_PROBE  \
    (EXAMPLE_FAULT_MODULE_ID * 0x1000000 | EXAMPLE_FAULT_EVENT_PROBE)
```

**日志宏**：必须定义模块级日志宏（例如`example_err/info`），使用 `dev_fmt` 包含 pid 前缀。非 netdev 驱动使用 `dev_*` 系列（参考 cdma），netdev 驱动使用 `netdev_*` 系列（参考 unic）。

**编译集成**：设计文档必须包含编译集成章节，覆盖：
- 模块 Kconfig 定义（`depends on`、`tristate`、`help`）
- 模块 Makefile 定义（ccflags 使用 `-I$(srctree)/$(src)`，禁止硬编码源码路径）
- 父级 Kconfig/Makefile 需要添加的 `source`/`obj` 语句

## Pitfalls
- 把 compile-fix 当成功能实现会掩盖设计问题。
- 复用默认远程配置而不核对 workspace，会在错误目录验证旧代码。
- 重复实现驱动内已有 helper（如 cmd buffer 填充、错误路径清理）→ 先搜索再写代码。
- 同类型变量分行声明未合并 → 检查合并例外条件是否满足。
- **仅参考一个同总线驱动** → 必须横向对比所有同总线驱动，不同驱动对同一框架接口的使用方式可能不同。
- **状态枚举缺少 INVALID** → 必须包含 INVALID = 0 作为初始值。
- **probe 失败不记录故障日志** → 必须调用 `ubase_adev_fault_log()`。
- **忘记父级 Kconfig source** → 新模块目录的 Kconfig 需要被父级 `source` 引用才能被编译系统发现。
