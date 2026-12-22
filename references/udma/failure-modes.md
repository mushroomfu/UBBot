# UDMA Failure Modes

| Failure mode | Risk | Required handling |
|---|---|---|
| Resource leak | Kernel memory, ID, or hardware object leak | Pair every allocation path with failure cleanup tests |
| Lock misuse | Deadlock or race in queue/resource state | Review lock order and interrupt context |
| Invalid queue state | Post/poll on invalid state corrupts data path | Test invalid transitions |
| Doorbell lifetime bug | Use-after-free or stale mapped page | Verify refcount, bitmap, mutex behavior |
| Segment token reuse | Unauthorized access after revoke/free | Test revoke and token invalidation |
| SVA bind leak | Stale address-space binding | Test bind/unbind and error rollback |
| CtrlQ failure loss | Debugging impossible on hardware failure | Preserve command, status, and diagnostics |
| Deferred verification mistaken for green | Route is live but compile/test did not run | Keep fail-closed deferred runner non-zero until a durable runner replaces it |
| Stub duplication | Unit tests mask wrong behavior | Run duplicate-stub checks where available |

## Diagnostic Rule

Failures must keep component name, resource identity, operation, return code, and relevant queue or CtrlQ status. A generic "UT failed" message is not sufficient for live promotion.
