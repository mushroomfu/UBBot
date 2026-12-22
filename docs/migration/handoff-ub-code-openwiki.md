# U09 Source Repo Handoff & Freeze Readiness Dossier — `ub-code-openwiki`

- **Source Repository**: `ub_sdk/ub-code-openwiki`
- **Locked Forensic Commit**: `8e4ce9a06a5913dce484686d45e27bed9904b4ce`
- **Migration Batch**: `U12` (`UB-knowledge` branch `feat/ubbot-phase1 @ 11f943c`) + `P04` (`UBBot` commit `78d8b29`)
- **Platform Archive Status**: **`待冻结`** (local source repository verified clean; platform read-only archival awaits `UB-knowledge` PR merge and repository administrator action)

## Migration Accounting

| Source Asset | Target | Status | Notes |
|---|---|---|---|
| `openwiki/**` (14 knowledge pages, 54 verified claims), `scripts/wiki.py`, `sources/**`, `benchmark/**`, `tests/test_wiki.py` | `UB-knowledge/wiki/**` | Merged (`11f943c`) | `wiki/scripts/wiki.py validate` PASS (14 pages, 54 claims) |
| Legacy path redirects (57 mappings) | `UB-knowledge/wiki/path-mapping.json` | Generated (`11f943c`) | Preserves backward navigation |
| Kernel commit-lock reconciliation (8 priority pages) | `UB-knowledge/wiki/openwiki/maintenance/kernel-lock-reconciliation.json` | Generated (`11f943c`) | Reconciles `ub-code-openwiki` lock against `UB-knowledge` baseline |
| Public filtered snapshot (`wiki/` + 34 public cards) | `dist-public/UB-knowledge-public/` (`release_id: public-phase1-20261215`) | Exported & Verified | Internal `logic` card strictly excluded; standalone `wiki.py validate` PASS |

## Freeze Scope Boundary

- `ub-code-openwiki` is scheduled for read-only archival (`待冻结`) once `UB-knowledge`'s `feat/ubbot-phase1` branch is merged.
- `UB-knowledge` itself remains an **ongoing public/UB-SDK collaboration repository** and is explicitly **excluded** from `U09` freeze.
