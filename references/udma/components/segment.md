# UDMA Component: Segment

Segment handles memory registration, access policy, token behavior, and UMMU integration.

## Access Classes

- LOCAL_ONLY
- READ
- WRITE
- ATOMIC

## Modes And Token Policy

| Area | Values |
|---|---|
| Mapping mode | PIN, NON_PIN, SVA |
| Token policy | TOKEN_NONE, PLAIN_TEXT |
| Unsupported policy | SIGNED unless future evidence proves support |

## Required Coverage

- register and destroy
- grant and revoke
- SVA grant/revoke
- token invalidation
- IOMMU/UMMU mapping failure rollback

## Review Focus

Segment changes are high-risk because they bridge access control and address translation. Review must cover permission, token lifetime, and cleanup ordering.
