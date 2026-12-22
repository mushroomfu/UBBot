# THIRD-PARTY AND MIGRATED COMPONENT NOTICES

This file records the provenance, source repository commit, applicable license,
and attribution notices for migrated and referenced components in `openeuler/UBBot`
(see Design Plan §5.6, §5.7, and `UBBot_Migration_License_Inventory.csv`).

## 1. Migrated Components Retaining MIT License

| Component Group | Source Repository & Locked Commit | License | Notice & Follow-up |
|---|---|---|---|
| Driver workflow baseline (`ub-workflow`, `ub-requirement`, `ub-design`, `ub-develop`, `ub-ut`, `ub-review`, `ub-patch`, `ub-compile`, `ub-deploy`, `ub-stc-exec`, `ub-puml`, 6 agents, module references) | `ub_sdk/ub-drv-develop` @ `fcb1e40301c81800e2919aefc090db091ff9732d` | MIT (see `LICENSES/MIT.txt`) | Original repository `LICENSE#L3` contains a copyright placeholder; source maintainer remediation is tracked in `UBBot_Migration_License_Inventory.csv`. |
| Reusable review & execution verification conventions | `ub_sdk/code-workflow` @ `e9d1cba6f56ff6eb478446b2e6aba6f74ed12236` | MIT (see `LICENSES/MIT.txt`) | Reusable patterns extracted via new commits with provenance attribution; original `LICENSE#L3` placeholder backfill tracked in source repo. |

## 2. Clean-Room Generalized Components (MulanPSL-2.0)

The following capabilities were re-authored/generalized in `openeuler/UBBot` under
`MulanPSL-2.0` without copying raw source files that lacked explicit root license
declarations in `ub_sdk/skills` (`4a0c483d3d7ff39bc0fa300003b39e859d69ec2e`) or
`ub_sdk/common_info` (`2e84c0d143716c977dd3e63bbfd2bfc097a803fd`):
- `ub-deploy` (incorporating generalized `kernel-deploy-and-reset` design)
- `openeuler-iso-install`
- `init-after-iso-install` (legacy alias `init_after_ISO_install`)
- `ub-commit-log-convert` (template-driven public converter)
- `openeuler-auto-push`, `ub-backport`, `track-ub-community-commits`
- `kdebug` troubleshooting framework (with provenance commit map in `docs/migration/P07-kdebug-history-map.json`)
- `kp-code-review-kernel`, `kp-code-review-userspace`, `openeuler-qemu-windows`, `skill-validator`

## 3. Public Recheck Component (MulanPSL-2.0)

- `engines/recheck_component.py` & `skills/code-review/recheck/`: exported from
  `ub_sdk/logic-vuln-pipeline` (root license `MulanPSL-2.0`), consolidating daily
  simplified A/B recheck contracts from `ub_sdk/logic-second-review` (`246ddf6f77648488f1cfb908916b813fa9f544cb`).

## 4. Referenced External Upstream Tools (Not Bundled)

| Tool | Upstream / Source Clue | License | Handling |
|---|---|---|---|
| `skill-creator` | `common_info@2e84c0d1` (`skills/skill-creator/LICENSE.txt`) | Apache-2.0 (`LICENSES/Apache-2.0.txt`) | Reference only in `catalog/external-tools.yaml`; not bundled. |
| `skill-vetter` | ClawHub / `common_info@2e84c0d1` | Pending upstream verification | Reference only; not bundled. |
| `self-improving-agent` (`self-improvement`) | `common_info@2e84c0d1` | Pending upstream verification | Reference only; not bundled. |
| `code-challenger` | `ub_sdk/logic-vuln-pipeline@cfb0734d` | MulanPSL-2.0 | External interface registration only; not bundled. |
