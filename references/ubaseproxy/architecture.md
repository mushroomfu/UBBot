# UBASEPROXY Architecture

## Applies-To
- requirement.domain-knowledge / design.architecture
- feature / bugfix / optimization

## Key-Rules
- UBASE核心是auxiliary bus provider；本模块是consumer driver。
- provider侧设备枚举、suffix、能力位和创建条件必须通过代码搜索确认，不得根据目录名猜测。
- `ubaseproxy_init`注册driver，`ubaseproxy_exit`反注册driver。
- `ubaseproxy_probe`分配并初始化设备私有状态，失败时记录故障事件。
- `ubaseproxy_remove`设置禁用/移除状态并完成对称清理。
- 当前阶段没有新增用户态ABI；新增跨态接口必须重新进行兼容性设计。

## Required-Checks
- [ ] provider实际创建了可匹配的auxiliary device
- [ ] probe/remove和register/unregister对称
- [ ] 失败路径不泄漏资源
- [ ] 匹配名来自provider代码证据

## Pitfalls
- 只查看consumer目录并猜测匹配名，会导致probe永远不触发。