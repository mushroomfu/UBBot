# UDMA Component: EID, Doorbell, And DFX

This component groups identity, notification, and observability surfaces that cross multiple UDMA subsystems.

## EID

- Represents a 128-bit entity identity.
- Includes SEID, UE, GUID, and an `is_ue` path in the current knowledge.
- Integrates with UMMU and CtrlQ operations.

## Doorbell

- Software doorbell entries are 4 bytes.
- Page management uses bitmap, refcount, and mutex behavior.
- JFR and JFC paths rely on correct doorbell lifetime.

## DFX

- Provides debug switches and tables for Jetty, JFR, JFS, JFC, Segment, EID, and Jetty Group.
- Must not hide runtime failures or change resource lifetime.

## Required Coverage

- EID create/query/destroy and error paths
- doorbell allocate/map/free and refcount behavior
- DFX query paths with disabled and enabled debug switch states
- diagnostics preserving identity and component table names
