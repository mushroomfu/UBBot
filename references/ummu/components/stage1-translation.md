# UMMU Component: Stage-1 Translation

Stage-1 translation maps process or kernel virtual address context into the device-visible translation pipeline. It is central to USVA and KSVA workflows.

## Main Facts

- S1 capability is advertised through capability registers such as CAP2.
- S1 configuration is represented by kernel state such as `ummu_s1_cfg`.
- PASID/SVA-style paths must keep process identity and translation ownership explicit.

## Required Coverage

- S1 enable/disable configuration
- invalid address and permission cases
- TLB or PLBI invalidation behavior
- SVA bind/unbind interaction where relevant
- fault recovery and IOPF reporting

## Failure Risks

Treating S1 as a generic DMA mapping can hide process-context bugs. Tests must preserve the identity used for translation and not only assert that a command returned success.
