# UMMU Conventions

## Naming

- Public user APIs use the `ummu_` domain and integer status returns.
- Kernel UAPI constants use stable `UMMU_IOC*` names.
- Structures that cross user/kernel boundaries must be treated as ABI-bearing.

## Control/Data Plane Split

- Use ioctl for allocation, invalidation, and control-plane configuration.
- Use mmap or shared memory for queue/data-plane paths.
- Keep queue entry formats explicit and covered by tests.

## Translation Design

- Document the selected mode before implementation: DMA, KSVA, USVA, S1, S2, or nested.
- ENTRY and TABLE MAPT modes need separate branch coverage.
- Permission bits must be validated rather than passed through unchecked.

## Error Handling

- Allocation failure must clean up all partially-created resources.
- Grant failure must not leak TID, segment, queue, or MAPT state.
- Ungrant/free must be idempotent only when explicitly designed and tested.

## Review Expectations

- UAPI layout changes require compatibility reasoning.
- Kernel paths require lock and interrupt context review.
- User-mode API changes require negative tests for errno and resource cleanup.
