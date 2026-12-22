# Change Workspace and Delta Format

> Shared layer: every in-flight change keeps its workflow artifacts in a namespaced workspace. Module-specific behavior details stay in module references or the change delta files.

## Workspace Layout

```text
ub-workspace/
  knowledge/
    registry.json
    versions/<module>/<knowledge-id>/v0001.json
    transactions/<operation-id>.json
  changes/
    <change-id>/
      detailed_design.md
      delta/
        <domain>/spec.md
      implementation_notes.md
      test_report.md
      module_review_report.md
      patch_report.md
      workflow_report.md
      .knowledge/
        events.ndjson
        episode.json
        candidates.json
        retrieved.json
        registry-receipt.json
      .integrity/
        snapshot-review-before.json
        snapshot-review-after.json
        snapshot-verify-before.json
        snapshot-verify-after.json
    archive/
      YYYY-MM-DD-<change-id>/
```

`<change-id>` uses a deterministic slug:

```text
<module>-<short-desc>-<date>
```

## Delta Format

`delta/<domain>/spec.md` records behavior contract changes using one of:

- `ADDED`
- `MODIFIED`
- `REMOVED`
- `IMPLEMENTATION-ONLY`

Example:

```markdown
# <Domain> Delta

## MODIFIED Requirement: <stable name>
Reason for the behavior change.

### Scenario: <case name>
Given an initial observable state
When a triggering action happens
Then the expected observable result occurs
```

`IMPLEMENTATION-ONLY` is valid only when the change intentionally has no externally observable behavior change. It must still cite the design item that proves why no behavior delta is required.

## Double Checkpoint

1. `ub-design` writes the initial delta beside `detailed_design.md`.
2. `closeout.archive` reconciles the final delta against implementation, verification, and review before merging behavior changes into `references/<module>/behavior/`.

The archive merge engine is `skills/ub-workflow/scripts/archive_spec.py`. It plans ADDED/MODIFIED/REMOVED operations per Requirement against the pre-archive baseline (unknown delta ops are rejected; MODIFIED never silently falls back to ADDED), writes formal specs only when the full plan is conflict-free, keeps backups plus a transaction record with automatic rollback, and produces an `archive_report.md`. `--dry-run` shares the same planner and emits a plan receipt that `--plan-file` re-validates before commit. Protocol details: `skills/ub-workflow/archive-protocol.md`.

## Rules

- Runtime change workspaces never live under the skill bundle directory.
- `workflow_report.md` indexes all artifacts by path.
- A confirmed workflow context automatically appends facts under `.knowledge/`; closeout always crystallizes the stream, including blocked or failed changes.
- Finalized candidates are automatically registered; only evidence-gated active versions are retrieved at the next workflow start.
- Runtime active knowledge is advisory and never silently merges into formal module references.
- Archive is explicit and auditable; patch generation does not silently merge behavior specs.
