# UBASEPROXY Failure Modes

## Probe Never Runs
- 类别：device-match
- 症状：模块加载成功但probe没有日志。
- 根因：consumer匹配名与provider注册名不一致，或provider能力条件不满足。
- 定位：搜索provider设备枚举、suffix、能力位与创建设备分支。
- 修复：使用provider源码确认的匹配名；不得根据目录名推断。

## Probe Allocation Failure
- 类别：resource-allocation
- 症状：probe返回ENOMEM。
- 根因：`devm_kzalloc`失败。
- 修复：记录故障事件并直接返回，不发布drvdata。

## Remove Reentry
- 类别：concurrency
- 症状：重复remove导致资源状态异常。
- 根因：缺少DISABLED状态的原子防重入。
- 修复：入口设置并检查禁用位，确保清理路径只执行一次。