---
name: openeuler-auto-push
description: W05 patch series validation, clean-baseline replay, per-file license check, personal-fork PR preview, and platform CI/approval/merge state tracker for openEuler kernel and userspace repositories.
---

# openeuler-auto-push (W05 Community Delivery Entrypoint)

- **Origin**: Generalized under `MulanPSL-2.0` from `skills/patch-compile-workflow/openeuler-auto-push` (`4a0c483d`).
- **Engine**: `engines/delivery_preview.py`.
- **Rules**:
  - Personal fork work branch -> upstream target branch PR only; never pushes directly to upstream default branches.
  - Offline/preview mode replays patches in an isolated clone with zero writes to real remote repositories.
  - Separately reports CI status, human review approval, and merge state strictly bound to current PR head commit.
