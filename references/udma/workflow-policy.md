# UDMA Workflow Policy

## Workflow Shape

UDMA historically used a multi-agent workflow for design, implementation, QA, and debugging. The unified skills layer now owns the route; the UDMA reference layer preserves the team workflow knowledge so `ub-leader --module udma` can apply it without hard-coding UDMA behavior into common skills.

## Phase Policy

| Phase | UDMA-specific emphasis |
|---|---|
| Design | Stack boundary, component ownership, UMMU interaction |
| Develop | Kernel C style, resource ownership, queue state |
| Test | UT first, STC for integration, explicit failure cases |
| Review | Resource lifetime, concurrency, API/security, diagnostics |
| Patch | Small patch scope, clear Why, no fake verification |

## Unified Profile Policy

- Keep UDMA facts in `references/udma/`.
- Do not add UDMA multi-agent fields to manifest schema.
- The manifest may use fail-closed deferred verification while CVO has explicitly chosen skills-first route promotion.
- Do not claim compile/test completion until the deferred runner is replaced by a real durable UDMA runner.

## Completion Policy

Skills-first routing is complete when the knowledge files exist, `_manifest.yaml` validates, `routing.md` points UDMA to `ub-leader | udma`, and smoke/lint stay green. Verification debt remains open until a real runner replaces deferred verification.
