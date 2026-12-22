---
name: second-review
description: On-demand independent recheck capability (W03) invoked exclusively through W02 code-review. Adjudicates existing findings as support, reject, or insufficient bound to exact commit and patch digest in an independent session.
---

# second-review (W03 On-Demand Recheck Component — U17 / P09)

- **Origin**: Exported as a public, zero-private-dependency component (`MulanPSL-2.0`) from `ub_sdk/logic-vuln-pipeline` (consolidating daily simplified A/B recheck from `ub_sdk/logic-second-review@246ddf6f`).
- **Entrypoint Rule**: Invoked strictly on-demand from `W02` (`code-review`); **NEVER** registered or installed as a standalone top-level workflow entrypoint.
- **Engine**: `engines/recheck_component.py`.
- For a versioned source bundle, pass `versioned_source_root` to the isolated recheck runner. The worker uses `engines/recheck_sources.py` to verify both trees and their diff, then collects source ranges. Check the independent session and the source binding before relying on a source verdict. Keep unsupported assertions and missing runtime evidence unresolved. Do not treat a source citation as proof of observed behavior.
- **Independent Grading**: W03 capability maturity is graded independently from W02 initial review; if W03 is absent or `community`, W02 initial review remains fully operational.
