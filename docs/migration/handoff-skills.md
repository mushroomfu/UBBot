# U09 Source Repo Handoff & Freeze Readiness Dossier — `skills`

- **Source Repository**: `ub_sdk/skills`
- **Locked Forensic Commit**: `4a0c483d3d7ff39bc0fa300003b39e859d69ec2e`
- **Source License**: `MulanPSL-2.0` (with Apache-2.0 / GPL-2.0 notices recorded where applicable)
- **Migration Batches**: `P02` (`e963391`), `P05` (`2dfb78f`), `P06` (`057fccd`), `P07` (`c0488eb`), `P08` (`9dbe14c`), `P11` (`e75850f`)
- **Platform Archive Status**: **`待冻结`** (local source repository verified clean; platform read-only archival awaits administrator execution after Phase-1 joint acceptance)

## Migration Accounting

| Source Asset | Target in `UBBot` | Status | Notes |
|---|---|---|---|
| `ub-patch-generate` + `ub-patch-validate` | `UBBot/skills/ub-patch/SKILL.md`, `UBBot/engines/patch_engine.py` | Merged (`P02`) | Aliases preserved in `catalog/skills.yaml` & `installer/cli.js` |
| `kernel-verify` / `ub-compile` | `UBBot/skills/ub-compile/SKILL.md`, `UBBot/engines/compile_runner.py` | Merged (`P02`) | Exact receipt schema enforced |
| `kp-code-review-{kernel,userspace}` | `UBBot/skills/kp-code-review-*/SKILL.md` | Migrated (`P05`) | Optional review rules |
| `kernel-deploy-and-reset`, `openeuler-iso-install`, `init_after_ISO_install`, `openeuler-qemu-windows` | `UBBot/skills/{ub-deploy,openeuler-iso-install,init-after-iso-install,openeuler-qemu-windows}/SKILL.md`, `UBBot/engines/lab_ops.py` | Generalized (`P06`) | All internal lab IPs/credentials stripped; alias `init_after_ISO_install` preserved |
| `kdebug` + `kdebug-{code,env,perf}` | `UBBot/workflows/kdebug/manifest.yaml`, `UBBot/skills/kdebug/**`, `UBBot/engines/kdebug_runner.py` | Migrated (`P07`) | 5-commit provenance map in `docs/migration/P07-kdebug-history-map.json` |
| `ub-commit-log-convert`, `openeuler-auto-push`, `ub-backport`, `track-ub-community-commits` | `UBBot/workflows/community-delivery/manifest.yaml`, `UBBot/skills/*/SKILL.md`, `UBBot/engines/{commit_log_converter,delivery_preview}.py` | Migrated (`P08`) | Local replay preview; zero unauthorized remote push |
| `skill-validator` | `UBBot/skills/skill-validator/SKILL.md`, `UBBot/engines/skill_validator.py` | Migrated (`P11`) | Cross-agent 7-client validation rules |
| `ub-code-analyze` | Excluded (`pending_license`) | **Withheld** | Excluded from public bundles pending upstream license confirmation (`U01`/`U08`) |

## Freeze Scope Boundary

- Scheduled for administrator read-only freeze (`待冻结`) after Phase-1 joint acceptance.
- Ongoing collaboration repositories (`UB-knowledge`, `ub-benchmark`, `logic-vuln-pipeline`) are **excluded** from `U09` freeze.
