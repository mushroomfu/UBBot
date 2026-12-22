---
name: track-ub-community-commits
description: Optional configurable community commit and merged-PR tracker for openEuler UB repositories. Uses user-configurable repository/branch rules and generic JSON/CSV export without hardcoded internal author lists or personal paths.
---

# track-ub-community-commits (Generalized Optional Community Tracker)

- **Origin**: Clean-room generalized under `MulanPSL-2.0` from `skills/track-ub-community-commits` (`4a0c483d`).
- **Configuration**: Reads repository and branch mappings from `catalog/sources-6repos.json` (or user-provided JSON config) and optional filter rules; decoupled from hardcoded internal author allowlists and personal filesystem paths.
- **Outputs**: Generic UTF-8 JSON and CSV exports with exact commit SHA, repository, branch, author, and PR metadata.
