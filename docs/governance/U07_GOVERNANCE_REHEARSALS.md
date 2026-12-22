# U07 Community Governance Rehearsals & Policy Verification

- **Scope**: `U07` (Design Plan §9.2 & §9.3)
- **Operating Model**: Independent sub-project operation under `sig-WayCa` with explicit `OWNERS.yaml`, `GOVERNANCE.md`, `CONTRIBUTING.md`, and `docs/community/JOIN_COMMUNITY.md`.
- **Automated Policy Engine**: [`engines/governance_policy.py`](../../engines/governance_policy.py) verified via [`tests/test_u20_u21_b03_rehearsals.py`](../../tests/test_u20_u21_b03_rehearsals.py).

## Rehearsed Governance Scenarios

| # | Scenario | Rule Verified | Rehearsal Outcome |
|---|---|---|---|
| 1 | Standard PR with author self-approval attempt | Self-review strictly rejected (`self_review_forbidden`); requires >=1 independent reviewer + DCO + license clearance | PASS (automated) |
| 2 | Governance / Release PR approval | Requires >=2 independent Maintainers without author overlap | PASS (automated) |
| 3 | `Community -> Official` capability promotion | Blocks promotion whenever 4-core-client official Benchmark, non-author blind-check freeze, license compliance, or dual-maintainer sign-off is missing; W03 graded independently of W02 | PASS (automated) |
| 4 | Private security disclosure SLA | High/Critical vulnerability must be privately disclosed, acknowledged <=48h, mitigated <=14d | PASS (automated) |
| 5 | External community PR & sig-WayCa escalation | Documented in `JOIN_COMMUNITY.md` & `GOVERNANCE.md`; live AtomGit PR merge awaits upstream repo creation (`openeuler/community#7822`) | Local policy PASS; external platform merge pending |
