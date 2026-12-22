# UMMU Component: Stage-2 Translation

Stage-2 translation covers second-stage or nested address translation. It is distinct from S1 and must be verified separately.

## Main Facts

- S2 capability is advertised separately from S1.
- Kernel state includes `ummu_s2_cfg`.
- Nested workflows compose S1 and S2 rather than replacing one with the other.

## Required Coverage

- S2 configuration and teardown
- nested mode configuration
- invalid stage composition
- invalidation scope for S2 and nested translations
- fault reporting when S2 translation fails

## Review Focus

S2 changes require explicit discussion of address domain, ownership, and invalidation scope. Do not accept tests that only exercise S1 while claiming nested coverage.
