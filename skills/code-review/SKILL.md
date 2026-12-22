---
name: code-review
description: Standalone read-only code quality review (W02) for ordinary Git repositories and UB projects. Checks requirement compliance, public interface compatibility, test coverage, and documentation; optionally dispatches on-demand independent recheck (W03).
---

# code-review (W02 — UBBot Main-Repo Generic Code Review)

- **Maintained By**: `openeuler/UBBot` main repository (`MulanPSL-2.0`, §3.5 / U19).
- **Engine**: `engines/code_review.py`.
- **Modes**:
  1. **Standalone Ordinary Project**: Review commit range, unified patch, or PR diff with optional requirement spec & test receipts. Zero UB/logic dependencies.
  2. **UB Project Review**: Optionally load `references/<module>/` and `kp-code-review-kernel` / `kp-code-review-userspace` checklists.
  3. **W01 Stage Invocation (`ub-review`)**: Preserves W01 preconditions (design, patch, compile receipt, UT receipt).
  4. **On-Demand Recheck (`W03`)**: Invoked only when user asks to verify existing findings; runs in independent session via `engines/recheck_component.py`. If recheck component is unavailable, W02 initial review remains fully functional.
