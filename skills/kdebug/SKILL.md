---
name: kdebug
description: Unified W04 troubleshooting entrypoint for UB drivers and userspace components. Performs progressive evidence collection, domain triage (code / env / perf), and structured repair handoff. Internal sub-skills kdebug-code, kdebug-env, and kdebug-perf are routed internally.
---

# kdebug (W04 Unified Troubleshooting Entrypoint)

- **Origin**: Generalized under `MulanPSL-2.0` from `skills/kunpeng-troubleshooting/skills/kdebug` (`4a0c483d`; full source commit history recorded in `docs/migration/P07-kdebug-history-map.json`).
- **Engine**: `engines/kdebug_runner.py`.
- **Internal Sub-branches** (never registered as standalone top-level skills):
  - `kdebug-code/SKILL.md`: Kernel/userspace code defect localization
  - `kdebug-env/SKILL.md`: Host environment, configuration, and dependency triage
  - `kdebug-perf/SKILL.md`: Performance bottleneck attribution vs measurement guidance
- **Session Storage**: `<project>/.ubbot-workspace/changes/<change-id>/kdebug-session.json` (project-isolated).
