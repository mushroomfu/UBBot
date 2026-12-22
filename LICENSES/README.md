# UBBot 许可适用范围与例外路径（第 5.7 节）

UBBot 按交付对象严格区分许可适用边界。**不得将主仓默认许可 `MulanPSL-2.0` 批量写入目标内核态或用户态业务源码、UAPI 头文件副本或第三方原有文件中。**

## 1. 主仓默认许可：`MulanPSL-2.0`

根目录 [../LICENSE](../LICENSE) 适用于 UBBot 主仓全部新增原创内容，包括：
- 主仓目录框架、构建与校验脚本（`engines/`、`scripts/`）
- 三渠道安装器与七端客户端适配器（`bin/`、`installer/`）
- 工作流清单与阶段协议（`workflows/`）
- 角色定义（`agents/`）
- UBBot 原创及通用化重写的 Skills（`skills/` 中标注 `MulanPSL-2.0` 的组件）
- 公开自检夹具、文档、治理规范与版本说明（`evals/`、`docs/`、`README.md`、`CONTRIBUTING.md`、`GOVERNANCE.md`）

支持注释的源码文件头统一标注：
```text
SPDX-License-Identifier: MulanPSL-2.0
```

## 2. 目标业务代码许可例外路径（W01 研发与 W05 交付核验）

当使用 UBBot 为 UB 社区源码仓生成、修改或打包补丁时，目标源码必须沿用目标社区仓、目标分支及对应目录/文件的既有许可：

| 社区仓 | 一期跟踪分支 | 目录 / 文件范围 | 适用许可 | 核对要求 |
|---|---|---|---|---|
| `openeuler/kernel` | `OLK-6.6` | `drivers/ub/**`, `drivers/net/ub/**`, `drivers/iommu/hisilicon/**`, `drivers/fwctl/ub/**` | `GPL-2.0+`（以同目录同类文件为准） | 遵循 Linux 内核许可规则 |
| `openeuler/kernel` | `OLK-6.6` | `include/uapi/**` | `GPL-2.0+ WITH Linux-syscall-note` | UAPI 头文件必须保留系统调用例外 |
| `openeuler/libcdma` | `openEuler-24.03-LTS-Next` | 核心用户态源码 | `MIT` | `kernel_headers/**` 保留 `GPL-2.0+ WITH Linux-syscall-note` |
| `openeuler/libummu` | `openEuler-24.03-LTS-Next` | 核心用户态源码 | `MIT` | `kernel_headers/**` 保留 `GPL-2.0+ WITH Linux-syscall-note` |
| `openeuler/ubctl` | `openEuler-24.03-LTS-Next` | 核心用户态源码 | `MIT` | `kernel_headers/**` 保留 `GPL-2.0 WITH Linux-syscall-note` |
| `openeuler/ubutils` | `openEuler-24.03-LTS-Next` | 核心用户态源码 | `MIT` | `setub/kernel_headers/**` 保留 `GPL-2.0+ WITH Linux-syscall-note` |
| `openeuler/umdk` | `master` | 核心用户态库 | `MIT` | `src/usock/ums/kmod/**` 按内核模块沿用 `GPL-2.0` |

## 3. 迁入与第三方组件许可

- 来自 `ub_sdk/ub-drv-develop` 与 `ub_sdk/code-workflow` 的迁入资产保留原 **MIT** 许可声明（全文见 [MIT.txt](MIT.txt)），并在 [../THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) 登记来源提交与版权补充跟踪事项。
- 仅作为外部指引登记的上游工具（如 `skill-creator` 的 **Apache-2.0**，全文见 [Apache-2.0.txt](Apache-2.0.txt)）不复制进入主仓默认发行包，仅保留版本与许可引用。
- 尚未在原仓补齐明确授权声明的历史文件不直接混入公开制品；主仓对应能力采用通用化 `MulanPSL-2.0` 实现或保留为待核项隔离。
