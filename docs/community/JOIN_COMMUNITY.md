# Joining the UBBot Community (`sig-WayCa`)

UBBot operates independently under openEuler **`sig-WayCa`**, with quarterly evaluations toward an independent SIG proposal (`U23`) once cross-organization participation and release maturity gates are met.

## 1. Community Roles & Progression

| Role | Scope | Requirements |
|---|---|---|
| Contributor | Issues, docs, tests, bugfixes, community skills | DCO sign-off (`Signed-off-by`), openEuler CLA, `MulanPSL-2.0` (or target-project license where applicable) |
| Committer | Review and merge approval in assigned module/workflow areas | Sustained high-quality PRs, domain expertise, approval by Maintainers (`OWNERS.yaml`) |
| Maintainer | Release governance, Official promotion sign-off, security handling | Committer track record, cross-workflow review responsibility, `sig-WayCa` ratification |

## 2. Contribution & Review Contract

- **No Self-Review**: A PR author may never approve or merge their own PR. At least one independent Committer/Maintainer review is mandatory (two Maintainers for Official promotion or governance changes).
- **Four Top-Level Entrypoints Invariant**: UBBot exposes strictly four installable top-level workflows (`W01`, `W02`, `W04`, `W05`). Independent recheck (`W03`) is invoked strictly on-demand under `W02` (`code-review`).
- **License & Notice Hygiene**:
  - UBBot original code, skills, and docs default to `MulanPSL-2.0`.
  - Generated target-project code follows target repository licenses (`GPL-2.0` / `GPL-2.0 WITH Linux-syscall-note` for kernel/UAPI, target userspace licenses for `ubutils`/`umdk`/`ubctl`, etc.).
  - Unverified-license third-party components are strictly excluded from public release artifacts.
- **Required Pre-PR Local Checks**:
  1. `python engines/catalog_validator.py --strict`
  2. `python engines/skill_validator.py skills`
  3. `python -B -m unittest discover -s tests -v`
  4. `node bin/ubbot.js doctor --json`

## 3. Workflow Maturity Lifecycle (`Community` -> `Official`)

Every workflow and capability (including W02 initial review and W03 on-demand recheck independently) starts at `Community` maturity until it passes:
1. Full 4-core-client official `ub-benchmark` verification (90% full / 85% held-out / 0 critical errors / domain metrics / paired gain).
2. Complete license and compliance clearance (`scripts/verify_release_compliance.py`).
3. Non-author human blind validation of the frozen benchmark suite (`已盲验` -> `已冻结`).
4. Dual-maintainer sign-off recorded in release notes.

## 4. Channels & Escalation

- **Repository & PRs**: `openeuler/UBBot` (pending upstream creation via `openeuler/community#7822`).
- **Governance & Disputes**: Escalate unresolved cross-module or cross-organization disputes to `sig-WayCa` maintainers via public mailing list / SIG meeting minutes.
- **Security Issues**: Report privately to Maintainers listed in `OWNERS.yaml` before public disclosure (initial acknowledgment SLA <= 48h, mitigation/advisory target <= 14 days for high/critical).
