# U09 Source Repo Handoff & Freeze Readiness Dossier — `common_info`

- **Source Repository**: `ub_sdk/common_info`
- **Locked Forensic Commit**: `2e84c0d143716c977dd3e63bbfd2bfc097a803fd`
- **Migration Batch**: `P06` (`057fccd`)
- **Platform Archive Status**: **`待冻结`** (local source repository verified clean; platform read-only archival awaits administrator action after Phase-1 joint acceptance)

## Migration Accounting

| Source Asset | Target in `UBBot` | Status | Notes |
|---|---|---|---|
| Environment deployment & post-ISO initialization conventions | `UBBot/engines/lab_ops.py` & `UBBot/skills/{ub-deploy,openeuler-iso-install,init-after-iso-install,openeuler-qemu-windows}/SKILL.md` | Generalized (`P06`) | All internal BMC/lab IPs, hostnames, and credentials replaced with RFC 5737 documentation placeholders & runtime parameter validation |
| Private internal infrastructure inventory | Retained internally (not migrated) | Excluded (`U11`) | Verified absent from all public bundles via `scripts/verify_release_compliance.py` |

## Freeze Scope Boundary

- Scheduled for administrator read-only freeze (`待冻结`) once public conventions in `UBBot` are ratified.
- Ongoing collaboration repositories (`UB-knowledge`, `ub-benchmark`, `logic-vuln-pipeline`) are **excluded** from `U09` freeze.
