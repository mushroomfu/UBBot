---
name: skill-validator
description: >
  Validate UBBot skill format, structure, YAML frontmatter, license metadata, and cross-agent
  portability across all seven supported AI clients. Use after creating or editing any skill
  before packaging, submitting PRs, or running catalog lock verification.
license: MulanPSL-2.0
---

# Skill Validator (UBBot Contributor & CI Tooling)

Cross-agent validation tool for UBBot skills. Migrated from `skills@4a0c483` (`MulanPSL-2.0`) and generalized to enforce UBBot's seven-client portability standards and catalog invariants.

## When to Use

- After creating or modifying any skill under `skills/`
- Before running `python engines/catalog_validator.py --strict --write-lock`
- During pull request review or release compliance checks

## Execution Steps

1. Identify the target skill directory (for example `skills/ub-patch`) or validate the full `skills/` directory tree.
2. Execute the deterministic validator engine:
   ```bash
   python engines/skill_validator.py skills
   ```
   or for a single skill:
   ```bash
   python engines/skill_validator.py skills/<skill-id>
   ```
3. Inspect the JSON output:
   - `error_count == 0` and `ok == true` is required to pass CI.
   - Address every `ERROR` (missing uppercase `SKILL.md`, invalid YAML frontmatter, oversized description > 1,536 chars, junk files such as `__pycache__`, path/name mismatch).
   - Review `WARNING` and `CROSS_AGENT_WARNING` items (client-specific syntax such as unescaped `$ARGUMENTS` or shell backtick bangs, missing examples, or hardcoded proprietary tool names).
4. Re-run `python engines/skill_validator.py skills` until `ok == true` and verify against `python engines/catalog_validator.py --strict`.

## Example Input & Output

- **Input**: `python engines/skill_validator.py skills/ub-patch`
- **Output**:
  ```json
  {
    "ok": true,
    "skills_checked": 1,
    "error_count": 0,
    "warning_count": 0
  }
  ```

## Cross-Agent Portability Rules

- Always use uppercase `SKILL.md` for case-sensitive filesystems.
- Keep `name` kebab-case (<= 64 chars) matching the skill directory name.
- Keep `description` + `when_to_use` combined <= 1,536 characters.
- Avoid client-specific prompt macros (`$ARGUMENTS`, `!` inline command syntax) without explicit standard CLI fallbacks.
- Never bundle `__pycache__`, `*.pyc`, `.DS_Store`, or unverified-license components.
