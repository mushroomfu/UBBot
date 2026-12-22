# UDMA Component: Jetty

Jetty is the main data-path object that binds queue families and transport modes.

## States And Types

| Category | Values |
|---|---|
| States | RESET, READY, SUSPENDED, ERROR, INVALID |
| Types | normal, DWQE, CCU |
| Transport | RM, RC, UM |

## Required Coverage

- create and destroy lifecycle
- reset to ready transition
- suspended and error handling
- post, flush, and invalid-state paths
- interaction with JFS, JFR, JFC, and Jetty Group

## Review Focus

Jetty changes require resource lifetime review, queue ownership review, and transport-mode coverage. A test that exercises only normal READY state is not enough.
