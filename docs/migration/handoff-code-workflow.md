# U09 Source Repo Handoff & Freeze Readiness Dossier — `code-workflow`

- **Source Repository**: `ub_sdk/code-workflow`
- **Locked Forensic Commit**: `e9d1cba6f56ff6eb478446b2e6aba6f74ed12236`
- **Migration Batches**: `P05` (`2dfb78f`), `P06` (`057fccd`)
- **Platform Archive Status**: **`待冻结`** (local working copy left untouched; platform read-only archival awaits administrator action after Phase-1 joint acceptance)

## Migration Accounting

| Source Asset | Target in `UBBot` | Status | Notes |
|---|---|---|---|
| `code-review` workflow & standalone rules | `UBBot/workflows/code-review/manifest.yaml`, `UBBot/skills/code-review/SKILL.md`, `UBBot/engines/code_review.py` | Migrated (`P05`) | Generalized for ordinary projects + UB rules + on-demand W03 hook |
| `ub-workflow` orchestration patterns | `UBBot/workflows/ub-workflow/manifest.yaml`, `UBBot/engines/cross_repo.py` | Migrated (`P06`) | Integrated with `ExecutionContext` and U04 cross-repo ABI checker |
| `check-patch-format` | Excluded (`pending_license`) | **Withheld** | Excluded from public bundles pending upstream license verification (`U01`/`U08`) |
| Historical behavioral evals (`ub_kernel_cases`, `contest_cases`) | Deduped against `ub-benchmark` Phase-1 50 tasks | Forensic Reference | Zero source overlap confirmed in `Question_Plan.md` §二 |

## Freeze Scope Boundary

- Scheduled for administrator read-only freeze (`待冻结`) after Phase-1 joint acceptance and resolution/disposition of `check-patch-format`.
- Ongoing collaboration repositories (`UB-knowledge`, `ub-benchmark`, `logic-vuln-pipeline`) are **excluded** from `U09` freeze.
