# UBUS Resource Lifecycle Behavior

## Purpose
Define externally observable lifecycle guarantees for UBUS entities and controller resources.

## Requirement: registered resources have symmetric cleanup
UBUS resource management MUST release entity and controller resources on failed registration, hotplug removal, and module unload paths.

### Scenario: registration fails after partial setup
Given a controller registration has allocated common resources and vendor ops context
When service initialization fails before topology enumeration completes
Then the failure path releases allocated resources and leaves no registered entity visible to callers

### Scenario: hotplug removal races with reset
Given an entity is visible and a reset path may hold recovery context
When hotplug removal begins for that entity
Then lifecycle state prevents stale recovery context from operating on released resources
