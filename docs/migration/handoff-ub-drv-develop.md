# U09 Source Repo Handoff & Freeze Readiness Dossier — `ub-drv-develop`

- **Source Repository**: `ub_sdk/ub-drv-develop`
- **Locked Forensic Commit**: `fcb1e40301c81800e2919aefc090db091ff9732d`
- **Source License**: `MIT` (preserved in `LICENSES/MIT.txt` and `THIRD_PARTY_NOTICES.md`)
- **Migration Batch**: `P06` (`UBBot` commit `057fccd`)
- **Platform Archive Status**: **`待冻结`** (local source repository left untouched & verified clean; read-only archival on hosting platform awaits repository administrator execution after Phase-1 joint acceptance)

## Migration Accounting

| Source Asset | Target in `UBBot` | Status | Notes |
|---|---|---|---|
| `skills/{ub-workflow,ub-requirement,ub-design,ub-develop,ub-review,ub-ut,ub-stc-exec,ub-puml}/SKILL.md` | `UBBot/skills/*/SKILL.md` | Migrated (`P06`) | MIT provenance retained in `THIRD_PARTY_NOTICES.md` |
| `agents/*` (driver development agents) | `UBBot/agents/*` | Migrated (`P06`) | Aligned with 4-workflow manifest (`workflows/ub-workflow/manifest.yaml`) |
| `references/*` + UNIC/UBCTL coverage | `UBBot/references/*` + `references/{unic,ubctl}/_manifest.yaml` | Migrated & Extended (`P06`) | Extended to cover all 7 Phase-1 UB modules |
| Legacy `0.9.0` standalone installer | Replaced by `@ubbot/cli` (`1.0.0-preview.1`) | Superseded (`P03`/`P10`) | Not used as `1.0.0` benchmark baseline per `Question_Plan.md` |

## Freeze Scope Boundary

- This repository is scheduled for read-only freeze (`待冻结`) once `openeuler/UBBot` is live and Phase-1 joint acceptance passes.
- Ongoing collaboration repositories (`UB-knowledge`, `ub-benchmark`, `logic-vuln-pipeline`) are **excluded** from `U09` freeze.
