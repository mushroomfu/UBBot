# U23 Q1 Independent SIG Readiness Evaluation Framework

- **Scope**: `U23` (Design Plan §9.2 — quarterly evaluation of independent SIG graduation from `sig-WayCa`)
- **Automated Evaluator**: `engines.governance_policy.evaluate_quarterly_sig_readiness()`

## Quarterly Graduation Criteria

| Dimension | Threshold | Phase-1 Baseline (2026-Q4 / Preview) | Status |
|---|---|---|---|
| Active contributors | >= 12 | 9 (initial 5 task groups) | Below threshold |
| Distinct participating organizations | >= 3 | 1 (initial core launch group) | Below threshold |
| Non-primary organization contribution share | >= 30% | 0% (pre-public release) | Below threshold |
| Stable quarterly releases shipped (`1.x.0`) | >= 2 | 0 (`1.0.0-preview.1` candidate only) | Below threshold |
| Official-maturity workflows | >= 3 | 0 (all capabilities remain `Community` until frozen blind-checked 4-core-client official benchmark passes) | Below threshold |
| Sustained monthly merged community PRs | >= 20 | 0 (upstream repo creation pending `openeuler/community#7822`) | Below threshold |

## Q1 Baseline Determination

- **Recommendation**: `remain_under_sig_wayca`
- **Next Scheduled Review**: End of Q1 following `1.0.0` GA and the first full quarterly stable cycle.
- **Automated Verification**: Covered by `tests/test_u20_u21_b03_rehearsals.py` testing both the honest Phase-1 `remain_under_sig_wayca` result and a future-quarter `ready_for_independent_sig_proposal` transition once all 6 thresholds are satisfied.
