# UBUS Code Paths

## Applies-To
- 语义阶段/子步骤：develop.implement
- 任务类型：feature / bugfix

## Load-When
- 开发阶段定位"改哪个文件"时

## Key-Rules（文件 → 职责）
| 文件 | 职责 | 常改场景 |
|---|---|---|
| `drivers/ub/ubus/ubus_driver.c` | 总线驱动入口 | 初始化、退出、全局注册 |
| `drivers/ub/ubus/enum.c` | 拓扑枚举 | 发现流程、TLV、路径 |
| `drivers/ub/ubus/config.c` | 配置空间 | CAP、寄存器访问 |
| `drivers/ub/ubus/msg.c` | 消息框架 | message code、收发 |
| `drivers/ub/ubus/resource.c` | 资源管理 | UB Base Spec 第 10 章相关变更 |
| `drivers/ub/ubus/reset.c` | reset | 端口、entity、设备恢复 |
| `drivers/ub/ubus/ras.c` | RAS 对外接口 | 错误检测与恢复 |
| `drivers/ub/ubus/services/ras.c` | RAS 服务 | 服务初始化和恢复调度 |
| `drivers/ub/ubus/services/hotplug/` | 热插拔服务 | 添加、移除、事件处理 |
| `drivers/ub/ubus/vendor/hisilicon/` | vendor 实现 | 硬件相关 ops |
| `include/ub/ubus/ubus.h` | 对外 API | 下游可见接口 |

## Required-Checks
- [ ] 变更落在 `_manifest.code_roots` 范围内
- [ ] 新增文件已加入 Makefile/Kconfig

## Pitfalls
- 新增源文件忘记加入 Makefile 或 Kconfig，会在部分配置下静默缺失。
- 修改 common 层接口后漏改 vendor ops，会在运行期才暴露。

## Examples
- 新增 reset 恢复：`reset.c` + `ras.c` + services + vendor ops + 对应 UT/STC。
