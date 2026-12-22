# UBASE/UNIC Reference Index

> UBASE/UNIC 驱动的模块知识入口。通用 `ub-*` skill 先读 `_manifest.yaml`，
> 再按阶段和影响范围加载本目录文档。

## 模块概览
- 定位：UBASE 提供 UB 设备公共能力，UNIC 在其上提供网络设备、队列和 ethtool 路径。
- 上游代码路径：`kernel/drivers/ub/ubase/`、`kernel/include/ub/ubase/`、`kernel/drivers/net/ub/unic/`。
- 关键子系统：device、cmdq、ctrlq、eq、mailbox、reset、qos、stats、pmem、rct、debugfs、UNIC netdev、channel、TX/RX。
- 关键门禁：涉及 kernel API、firmware opcode、cmdq、mailbox 或硬件字段时，设计必须先获用户确认。
- 验证边界：LLT 由真实脚本编排远程 SSH 编译和运行；本 profile canary 只验证契约，不连接远程服务器。

## 目录导航
| 文件 | 内容 | 喂给阶段子步骤 | 必填 |
|---|---|---|---|
| `architecture.md` | UBASE/UNIC 分层与关键路径 | requirement.domain-knowledge / design.architecture | 是 |
| `api.md` | 公共接口与错误语义 | design.interface / develop.implement / test.ut-gen | 是 |
| `data-structures.md` | 核心结构体、状态和锁 | design.data-structures | 是 |
| `code-paths.md` | 文件到职责 | develop.implement | 是 |
| `conventions.md` | 模块约定与设计 hard gate | requirement.spec-basis / develop / review | 是 |
| `spec-protocol.md` | firmware、kernel API、KABI 核对协议 | requirement.spec-basis / review.spec-review | 是 |
| `test-conventions.md` | 逐 case LLT、STC、mock、coverage、perf | test / verify | 是 |
| `verification-matrix.md` | LLT、STC、性能和交付边界 | verify | 是 |
| `workflow-policy.md` | 执行顺序、UT 协议、closeout | workflow 横切 | 是 |
| `failure-modes.md` | 故障模式库 | 横切 debug | 是 |
| `stc-conventions.md` | STC 生成约定（ID 格式、模块表、常量、验证规则） | design.stc | 是 |
| `stc-modules.md` | 22 个测试模块定义与依赖关系（权威源） | design.stc | 是 |
| `stc-test-case-structure.md` | STC 用例字段结构与 Excel 列定义 | design.stc | 是 |
| `stc-environment.md` | STC 环境变量定义与检查脚本 | design.stc / stc-exec | 是 |
| `stc-validation.md` | STC 校验规则明细（fail loop 按需读） | design.stc fail loop | 按需 |
| `components/*.md` | cmdq、UNIC channel、远程 LLT、STC 高风险知识 | 按需 | 按需 |
| `scripts/ut_workflow.sh` + `ut_test_config.ini` | LLT runner 及其配置（manifest `remote-ut-llt` 调用） | test | 是 |
