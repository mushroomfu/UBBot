# UMMU Workflow Policy

## Development Flow

1. Start from requirement and translation-mode selection.
2. Produce architecture, functional, and interface design using the UMMU design skills.
3. Use TDD for user API and kernel behaviors when tests are in scope.
4. Run the manifest runner for build-only evidence, or a stricter reviewed runner
   when test execution is in scope.
5. Request cross-individual review for UAPI, kernel integration, and verification changes.

## Conditional Workflow

UMMU has conditional design choices such as S1/S2/nested mode and ENTRY/TABLE MAPT mode. These choices belong in UMMU-specific workflow skills and references. They do not require manifest schema fields such as `orchestration.mode` or `conditional`.

## Reference Discipline

- Keep module-specific facts in `references/ummu/`.
- Keep shared lifecycle concepts in `references/_shared/`.
- Do not add UMMU-specific terms to `_shared` docs unless the term is truly cross-module.

## Live Profile Policy

The live profile is promoted with build-only verification after separate review.
Reference generation alone is still not enough for future route or verification-level
changes. Any upgrade from build-only to test execution needs a durable runner,
fresh evidence, and cross-individual review.
