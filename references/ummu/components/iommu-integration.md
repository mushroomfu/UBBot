# UMMU Component: IOMMU Integration

The kernel integration lives under the HiSilicon IOMMU driver path and connects UMMU UAPI state with hardware queues, interrupts, and translation resources.

## Main Areas

| Area | Scope |
|---|---|
| Device state | `ummu_device`, capabilities, probe/init |
| Queues | `ummu_queue`, `ummu_mcmdq`, `ummu_evtq` |
| Translation tables | TECT/TCT tables and TECTE/TCTE entries |
| Interrupts | MSI/event reporting |
| Faults | IOPF and PRI recovery |

## Required Coverage

- probe/init and teardown
- queue command and completion handling
- interrupt/event delivery
- IOPF/PRI fault paths
- ioctl/mmap validation

## Live Gate

IOMMU integration cannot be promoted by reference docs alone. A real runner must exercise the kernel path or provide durable reports from a target that supports the relevant device behavior.
