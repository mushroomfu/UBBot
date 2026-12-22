# CDMA Stop Flow

## Applies-To
- 子步骤：design.functional / develop.implement / verify.regression

## Responsibilities
- reset、注销和 remove 前停止流量，阻止新任务并回收资源。

## Key-Rules
- 先切换设备状态，再通知 client 停止提交。
- 等待在途 DMA 完成后回收 queue、segment 与 context。
- doorbell 解映射后才能保证没有新任务下发。

## Required-Checks
- [ ] 有流量 reset 与无流量 reset 分别验证
- [ ] client 通知、等待与回收顺序正确
- [ ] 异常路径不会遗留资源
