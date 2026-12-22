# UMMU Code Paths

## Source Roots

| Root | Purpose |
|---|---|
| `libummu` | Canonical user-mode UMMU library path |
| `drivers/iommu/hisilicon` | Canonical in-tree UMMU/IOMMU driver path |

The CVO-provided local checkouts for dry-run validation are:

- user-mode: `<WORKSPACE>/libummu`
- kernel-mode: `<WORKSPACE>/kernel/drivers/iommu/hisilicon`

The manifest keeps only portable intent roots. Local validation supplies the absolute checkout through `UMMU_SOURCE_DIR`; for kernel-mode Kbuild, the runner infers the kernel root from that path unless `UMMU_KERNEL_ROOT` is set explicitly.

## User-Mode Files

The user-mode CMake source is present under the CVO-provided `user_rep/libummu` checkout.

| File | Scope |
|---|---|
| `include/ummu_api.h` | Public API declarations |
| `ummu_main.c` | API orchestration and top-level lifecycle |
| `ummu_mapt.c`, `ummu_mapt.h` | MAPT table/entry operations |
| `ummu_queue.c`, `ummu_queue.h` | Command/completion queue handling |
| `ummu_resource.c`, `ummu_resource.h` | Resource allocation and ownership |
| `ummu_level_block.c`, `ummu_level_block.h` | Level block management |
| `ummu_seg_mng.c`, `ummu_seg_mng.h` | Segment grant/ungrant metadata |

## Kernel Paths

| Area | Expected scope |
|---|---|
| Device probe/init | Capability discovery and device registration |
| UAPI handlers | ioctl/mmap entrypoints and validation |
| Queue management | MCMDQ, event queue, interrupts |
| Translation config | S1, S2, nested, TECT/TCT tables and entries |
| Fault handling | IOPF/PRI, invalidation, recovery |

## Path Policy

`_manifest.yaml` uses portable repository-relative intent roots (`libummu/` and `drivers/iommu/hisilicon/`). The durable runner locates real sources through `UMMU_SOURCE_DIR` and kernel test assets through `UMMU_KERNEL_DIR` because this skills repository is not either source checkout.
