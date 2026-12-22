# UMMU API Reference

## Public User API

The exported user API is declared in `include/ummu_api.h`.

| API | Purpose |
|---|---|
| `allocate_tid` | Allocate a translation identifier for later memory grants |
| `grant` | Grant access to a memory segment with specific permissions and mode |
| `ungrant` | Revoke a previously granted mapping |
| `ungrant_by_token` | Revoke by returned token or token-equivalent identity |
| `free_tid` | Release the TID and associated resources |

## Permission Encodings

| Permission | Value |
|---|---:|
| Write | `1` |
| Read | `2` |
| Read/write | `3` |
| Atomic write | `5` |
| Atomic read | `6` |
| Atomic read/write | `7` |

## Mapping Modes

| Mode | Value | Meaning |
|---|---:|---|
| `TABLE` | `0` | MAPT table mode |
| `ENTRY` | `1` | Single-entry mapping mode |

## Kernel UAPI

| Command | Purpose |
|---|---|
| `UMMU_IOCALLOC_TID` | Allocate TID resources |
| `UMMU_IOCFREE_TID` | Free TID resources |
| `UMMU_IOCPLBI_VA` | Invalidate by virtual address |
| `UMMU_IOCPLBI_ALL` | Invalidate all relevant translations |

## mmap Surface

| Type | Purpose |
|---|---|
| `MMAP_TYPE_BLOCK` | Map block-backed state or data |
| `MMAP_TYPE_MUTIQ` | Map multi-queue resources |

## Error Contract

All public APIs should return integer status and use standard errno semantics. Tests must verify both the success path and failure cleanup for allocation, grant, ungrant, and free.
