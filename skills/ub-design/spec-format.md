# Behavior Spec Format

> Shared layer: this file defines the format for behavior specs. Module-specific terms belong only under `references/<module>/behavior/`.

## Applies-To
- Artifact: `behavior_spec`
- Substeps: `requirement.spec-basis`, `design.functional`, `review.spec-review`

## Required Structure

Each behavior spec is stored at:

```text
references/<module>/behavior/<domain>/spec.md
```

Each `spec.md` must include:

```markdown
# <Domain> Behavior

## Purpose
One short paragraph describing the externally observable behavior.

## Requirement: <stable name>
The implementation MUST describe one normative behavior.

### Scenario: <case name>
Given an initial observable state
When a triggering action happens
Then the expected observable result occurs
```

## Rules

- Requirement text uses RFC 2119 keywords: `MUST`, `MUST NOT`, `SHALL`, `SHALL NOT`, `SHOULD`, `SHOULD NOT`, or `MAY`.
- Scenarios use GIVEN/WHEN/THEN as independent lines.
- Requirements describe current behavior, not implementation tasks.
- Implementation-only changes may cite "no behavior change" in the workflow artifact, but do not invent empty behavior specs.
- Module-specific protocol chapters, register names, component names, or code paths stay in module references, not this shared format file.

## Lint Contract

`lint.py` validates (per item, not per document):
- `behavior_root` is a relative path inside `references/<module>/`.
- `behavior_root` contains at least one `spec.md` when declared.
- Each spec has exactly one top-level title and a non-empty `## Purpose` body.
- Every `## Requirement: <stable name>` individually:
  - has a non-empty stable name; duplicate Requirement names in one file are rejected;
  - its own intro text contains an RFC 2119 keyword (`MUST`/`MUST NOT`/`SHALL`/`SHALL NOT`/`SHOULD`/`SHOULD NOT`/`MAY`);
  - contains at least one `### Scenario:`.
- Every `### Scenario: <case name>` individually has `Given`/`When`/`Then` lines.
- A `### Scenario:` outside any `## Requirement:` is rejected.
- Headings inside fenced code blocks are ignored.
