---
name: ub-backport
description: Optional cross-branch patch backport analysis and applicability verification guide for openEuler UB repositories.
---

# ub-backport (Optional W05 Cross-Branch Backport Skill)

- **Origin**: Clean-room generalized under `MulanPSL-2.0` from `skills/ub-backport` (`4a0c483d`).
- **Principles**: Always verify applicability against the exact target branch (`OLK-6.6`, `openEuler-24.03-LTS-Next`, or explicit stable branch) and record source commit, context differences, and missing prerequisites rather than assuming single-version adaptations are universal.
