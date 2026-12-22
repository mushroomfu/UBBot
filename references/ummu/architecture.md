# UMMU Architecture

UMMU is split across user-mode allocation/mapping logic, kernel UAPI handling, and hardware translation resources under the HiSilicon IOMMU driver.

## Layers

| Layer | Responsibility | Source evidence |
|---|---|---|
| User API | Allocate/free TID, grant/ungrant memory permissions, maintain MAPT state | `include/ummu_api.h`, user-mode manual |
| User implementation | MAPT management, command queues, resource tracking, segment metadata | `ummu_main.c`, `ummu_mapt.c`, `ummu_queue.c`, `ummu_resource.c`, `ummu_seg_mng.c` |
| Kernel UAPI | ioctl and mmap entrypoints for TID lifecycle, invalidation, queue mapping | kernel software manual |
| Kernel driver | Device capability discovery, S1/S2 config, queues, event handling, interrupts | `drivers/iommu/hisilicon` |
| Hardware | TECT/TCT tables, TECTE/TCTE entries, MAPT capability, MSI/interrupt registers | register map |

## Main Workflows

1. TID allocation creates user-visible identity and kernel resources.
2. Grant maps user memory into MAPT or entry mode and returns a token-like mapping.
3. DMA/KSVA/USVA translation uses S1, S2, or nested mode depending on workload.
4. IOPF/PRI events surface translation faults and require deterministic recovery.
5. Ungrant/free tears down mappings, invalidates translations, and releases resources.

## Design Rules

- Use ioctl for control plane operations and mmap/shared memory for high-volume queue data.
- Treat ENTRY versus TABLE mode as a design choice, not a formatting detail.
- Keep UAPI structs stable once exposed; compatibility work belongs in explicit versioning, not silent layout edits.
- Do not collapse S1, S2, and nested mode into one generic "translation" path in documentation or tests.
