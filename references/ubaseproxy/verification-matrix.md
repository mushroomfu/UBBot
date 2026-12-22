# UBASEPROXY Verification Matrix

## 配置矩阵
| 配置 | 预期 |
|---|---|
| `CONFIG_UB_UBASEPROXY=m` | 生成模块且无编译错误 |
| `CONFIG_UB_UBASEPROXY=y` | 内建编译通过 |
| `CONFIG_UB_UBASEPROXY=n` | 父级构建不包含本模块对象 |

## 功能验证
- provider条件满足时，匹配设备并进入probe。
- provider条件不满足时，不创建或不匹配设备。
- 模块加载/卸载时register/unregister对称。
- remove防重入，状态最终一致。

## 异常验证
- 私有数据分配失败返回ENOMEM并记录故障。
- driver注册失败不留下半初始化状态。
- probe/remove并发不重复释放资源。

## Required-Checks
- [ ] 配置矩阵完成
- [ ] mockcpp/GTest用例完成
- [ ] 目标硬件probe/remove验证完成或明确标记待执行