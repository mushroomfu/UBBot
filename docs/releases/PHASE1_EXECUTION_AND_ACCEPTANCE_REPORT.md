# UBBot V2.0 Phase-1 Execution & Acceptance Report (`1.0.0-preview.1` Candidate)

- **Design Baseline**: `UBBot_Complete_Design_Plan_v2.md`, `UBBot_Migration_Candidates.yaml`, `UBBot_Migration_License_Inventory.csv`, `UBBot_Benchmark/Question_Plan.md`, `UBBot_Benchmark/Runtime_Estimate.md`
- **Target Version**: `1.0.0-preview.1` (Git + Release candidate artifacts ready under npm-delay preview rule; `1.0.0` GA strictly requires all 3 channels + external platform/human gates listed in §4)
- **Overall Maturity Posture**: All 4 installable top-level workflows (`W01`, `W02`, `W04`, `W05`) and on-demand `W03` recheck component remain **`Community`** until non-author human blind validation (`已盲验` -> `已冻结`) and live 4-core-client centralized Magpie / `DeepSeek-V4.1-Flash-1214` official benchmark runs pass.

---

## 1. Repository & Batch Delivery Matrix (`P01`–`P12`)

| Batch | Scope / Tasks | Repository & Branch | Verification Evidence |
|---|---|---|---|
| `P01` | `U01`, `U02`, `U06`: Forensic source audit, 54-row license inventory, canonical `MulanPSL-2.0` + `LICENSES/` + `THIRD_PARTY_NOTICES.md`, `catalog/*`, `catalog_validator.py` | `UBBot` (`master @ 00bc13b`) | `test_p01_p02.py` (10/10 PASS), `catalog_validator.py --strict` PASS |
| `P02` | `U02`: `report_schema.py`, `execution_context.py`, `license_resolver.py`, `patch_engine.py`, `compile_runner.py`, `ub-patch`, `ub-compile` | `UBBot` (`master @ e963391`) | `test_p01_p02.py` (10/10 PASS) |
| `P03` | `U03`, `U20`, `U21`: Zero-dep Node.js `@ubbot/cli` `1.0.0-preview.1`, 3-channel installer, `guard-no-publish.js`, lifecycle & SemVer maintenance window | `UBBot` (`master @ e30d2b0`) | `test_installer_7clients.py` (15/15 PASS) |
| `P04` | `U05`, `U12`–`U16`: `UB-knowledge` openwiki merge (14 pages, 54 claims, 57 redirects), `native_review` wiki workflow, incremental sync, release cadence, filtered public export (34 public cards, 1 internal `logic` card excluded), UBBot `knowledge_client.py` | `UB-knowledge` (`feat/ubbot-phase1 @ 11f943c`) + `UBBot` (`master @ 78d8b29`) | `wiki.py validate` PASS, `test_ubbot_phase1_knowledge.py` (5/5 PASS), `test_p04_knowledge_client.py` (1/1 PASS) |
| `P05` | `W02`: Standalone read-only code review, ordinary-project CLI fixture, UB optional rule packs, on-demand W03 hook | `UBBot` (`master @ 2dfb78f`) | `test_p05_code_review.py` (3/3 PASS) |
| `P06` | `W01`, `U04`, `U10`: Migrated MIT driver agents/skills/refs + UNIC/UBCTL coverage, cross-repo ABI engine (5 §6.1 pairs + 5 §6.2 cases), generalized lab-ops skills | `UBBot` (`master @ 057fccd`) | `test_p06_driver_and_u04_u10.py` (3/3 PASS) |
| `P07` | `W04`: Progressive evidence KDebug engine + `kdebug-{code,env,perf}` + 5-commit provenance map | `UBBot` (`master @ c0488eb`) | `test_p07_kdebug.py` (3/3 PASS) |
| `P08` | `W05`, `U10`: Commit log converter + isolated git replay delivery preview & stepwise platform state machine | `UBBot` (`master @ 9dbe14c`) | `test_p08_delivery_and_u10.py` (2/2 PASS) |
| `P09` | `W03`, `U17`, `U18`: Consolidated simplified A/B recheck into `logic-vuln-pipeline`, exported zero-private-dep `recheck_component.py` to `UBBot`, built U18 human-confirmed invalid-finding draft card pipeline | `logic-vuln-pipeline` (`feat/ubbot-phase1 @ 93ba31c`) + `UBBot` (`master @ 37eaacb`) | `test_p09_recheck.py` (4/4 PASS), `test_u17_u18.py` (2/2 PASS) |
| `P10` | `U03`, `U22`: 7-client adapters (`opencode`, `dsh`, `codex`, `claude`, `zcode`, `kimi`, `agy`) with <2KB lazy stubs + U22 public interface compatibility baseline | `UBBot` (`master @ 1d38200`) | `test_installer_7clients.py` (15/15 PASS), `verify_compat.py` PASS |
| `P11` | `B01`, `B02`, `U11-bench`: `ub-benchmark` `workflow_v1` (Magpie dual reconcile, 7-client 3/2/16 scheduler, §7.3.4 5-assessment grader, 50 Phase-1 tasks + 150 verified controls, leak-free 35-task public export) + UBBot `skill-validator`, `benchmark-lock.json`, `linkage_runner.py` (`W04->W01->W02->[W03]->W05` + stale invalidation) | `ub-benchmark` (`feat/ubbot-phase1 @ a1c5bcbb`) + `UBBot` (`master @ e75850f`) | `ubbench verify` + 68/68 tests PASS; `test_p11_evals_and_linkage.py` (3/3 PASS) |
| `P12` | `U07`, `U08`, `U09`, `U11`, `U20`, `U21`, `U23`, `B03`: Governance docs & policy engine, inter-quarter patch & 3-quarter rolling maintenance rehearsals, synthetic B03 + honest live host probe, 6 per-repo `U09` handoff dossiers (`待冻结`), 3-channel parity & leak compliance gate | `UBBot` (`master` P12 commit) | `test_u20_u21_b03_rehearsals.py` (4/4 PASS), `verify_release_compliance.py` PASS |

---

## 2. Candidate Distribution Artifacts (`../dist-public/`)

| Artifact | Purpose | Compliance Status |
|---|---|---|
| `ubbot-release-1.0.0-preview.1-offline.tar.gz` | Offline Release bundle (full managed payload + `release-manifest.json`) | 100% SHA-256 parity with Git `HEAD` & npm tarball |
| `release-manifest-1.0.0-preview.1.json` | Standalone release manifest bound to `UBBot` `P12` commit SHA | Verified by `verify_release_compliance.py` |
| `ubbot-cli-1.0.0-preview.1.tgz` | Local npm candidate tarball (`@ubbot/cli@1.0.0-preview.1`, `prepublishOnly` guard active) | 100% SHA-256 parity on managed payload |
| `UB-knowledge-public/` | Filtered public knowledge snapshot (`public-phase1-20261215`, 34 public cards + 14 wiki pages, internal `logic` card excluded) | Standalone `wiki.py validate` PASS, zero internal leaks |
| `ub-benchmark-public/` | Filtered public benchmark snapshot (`ub-benchmark-public-phase1-20261215`, `product-v1.1` + 35 public workflow-v1 tasks, 15 held-out & `evaluator/workflow-v1/` excluded) | Standalone `ubbench verify` PASS, zero leaks |

---

## 3. Forensic Source Repository Integrity

All forensic source repositories remain untouched at their locked commits (`ub-drv-develop@fcb1e40`, `skills@4a0c483`, `common_info@2e84c0d`, `logic-second-review@246ddf6`, `ub-code-openwiki@8e4ce9a`, `community@13d815848` with `dirty=0`; `code-workflow@e9d1cba` untouched). Active collaboration repos (`UB-knowledge`, `logic-vuln-pipeline`, `ub-benchmark`) preserve their `main` branches verbatim at their locked commits and isolate all Phase-1 changes on `feat/ubbot-phase1`.

---

## 4. Explicit External Platform & Human Blockers (Required Before `1.0.0` GA)

No external platform actions, human approvals, or live centralized model runs were simulated or fabricated. The following external gates remain strictly outside local workspace execution:

| Blocker | Impacted Tasks | Current Local Status | Required External / Human Action |
|---|---|---|---|
| Upstream `openeuler/UBBot` repository creation (`openeuler/community#7822`) | `U02`, `U07`, `U08`, `U11` | Local `UBBot` (`master`) complete & clean | Merge `openeuler/community#7822`, push signed Git tag `v1.0.0-preview.1`, upload GitHub/AtomGit Release assets |
| `@ubbot` npm organization registration & publisher 2FA handoff | `U03`, `U08`, `U21` | `ubbot-cli-1.0.0-preview.1.tgz` packed & parity-verified (`prepublishOnly` guard intact) | Register `@ubbot` org, configure backup publisher, publish `1.0.0-preview.1` (`preview` tag) and `1.0.0` (`latest` tag after GA acceptance). Preview may ship via Git + Release first; `1.0.0` requires all 3 channels |
| AtomGit personal fork PRs & human `native_review` merges for `UB-knowledge`, `logic-vuln-pipeline`, `ub-benchmark` | `U05`, `U12`–`U18`, `B01`, `B02` | Clean local `feat/ubbot-phase1` branches tested & verified | Push branches to personal forks, open PRs, obtain independent human `native_review` approvals & merge |
| Non-author human blind validation (`已盲验` -> `已冻结`) of the 50 Phase-1 `ub-benchmark` tasks | `B02`, `B03`, `U08` | All 50 tasks authored (`model_equivalent`) with 150/150 automated controls passing (`authored_controls_verified_pending_non_author_blind_check`) | Independent non-author human reviewers blind-validate all 50 tasks and freeze the official suite |
| Live centralized Magpie gateway, `DeepSeek-V4.1-Flash-1214` (`high`) API, and missing client binaries (`dsh`, `zcode`, `kimi`, `agy`) | `B03`, `U08` | Synthetic 70/400/1,560 pipeline verified; host probe recorded in `B03_ENVIRONMENT_AND_REHEARSAL_RECEIPT.json` (`opencode`/`codex`/`claude` found; `dsh`/`zcode`/`kimi`/`agy`/`magpie` absent) | Provision centralized Magpie + all 7 client harnesses + target kernel/hardware build hosts; execute 70 calibration -> 400 preview regression -> 1,560 official runs |
| Upstream license confirmation for `check-patch-format` and `ub-code-analyze` | `U01`, `U08` | Withheld from all public bundles (verified by `verify_release_compliance.py`) | Obtain written upstream license confirmation before bundling, or formally retire |
| Repository administrator read-only archival of the 6 legacy source repos | `U09` | 6 per-repo handoff dossiers written (`待冻结`) | Repository administrators freeze the 6 legacy source repos after Phase-1 joint acceptance |
