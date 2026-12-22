# CDMA API

## Applies-To
- 子步骤：design.interface / develop.implement / test.ut-gen

## Key-Rules
- 内核导出 API：`dma_get_device_list`、`dma_create_context`、`dma_alloc_queue`、`dma_register_seg`、`dma_write`、`dma_read`、`dma_cas`、`dma_faa`、`dma_poll_queue`。
- 用户态 API 与内核态资源保持对称：设备、上下文、队列、segment、传输、完成事件。
- ioctl 命令通过字符设备进入内核；新增命令必须同步 UAPI 定义、内核处理和用户态封装。
- mmap 用于 JFC page 与 JFS DSQE doorbell；offset 编码和页类型不得静默变更。
- 用户输入不可信：长度、索引、句柄、深度、地址和 copy_from_user / copy_to_user 返回值都要校验。

## Required-Checks
- [ ] 新增 API 返回值与错误码符合既有语义
- [ ] ioctl 参数校验覆盖边界与错误路径
- [ ] UAPI 与用户态 ABI 副本同步
- [ ] 对应 UT / Mock 已更新

## Pitfalls
- 漏同步 `libcdma/kernel_headers/cdma_abi.h` 会让用户态与内核态 ABI 分叉。
- 将用户态长度直接用于分配或拷贝会引入越界风险。
