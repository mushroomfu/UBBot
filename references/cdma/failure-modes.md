# CDMA Failure Modes

## Applies-To
- 横切：任何阶段遇到问题

## 本地编译绕过远程约束
- 类别：workflow_violation
- 症状：本地出现 gcc、g++、make 或 cmake 编译动作。
- 根因：跳过 `remote-compiler` SSH 边界。
- 修复：停止本地编译，展示 SSH 配置并委派远程 runner。
- 经验：CDMA 编译位置是 hard gate，不是偏好。

## ABI 副本漂移
- 类别：abi_drift
- 症状：用户态与内核态 ioctl 结构或命令号不一致。
- 根因：只修改 UAPI，漏同步用户态 ABI 副本。
- 修复：同步两侧头文件并补跨态 UT。
- 经验：ABI 改动必须成对审查。

## 资源生命周期不对称
- 类别：resource_leak
- 症状：queue、segment、context 或 TP 在错误路径残留。
- 根因：IDR、refcount 或 goto 回收链漏项。
- 修复：按分配逆序补回收并覆盖异常路径。
- 经验：异步事件与 reset 场景要一起审查。

## 数据路径性能回退
- 类别：performance_regression
- 症状：吞吐下降或延迟上升。
- 根因：热路径新增分配、长锁区、日志或多余校验。
- 修复：移出热路径并用同环境基线复测。
