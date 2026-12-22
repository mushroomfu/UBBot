# SPDX-License-Identifier: MulanPSL-2.0
"""Comprehensive automated tests for U03, U20, U21, U22 (P03 + P10).

Verifies all scenarios from Question_Plan.md lines 66-126 in isolated --home sandboxes:
- 3 channels (git, release_offline, npm local candidate tarball) x 7 clients = 21 install checks
- Same-version byte-level consistency across all 3 channels
- 7 clients x 4 top-level entrypoints = 28 entrypoint checks (W03 never registered standalone)
- Mixed maturity (W02 review Official + W03 recheck Community), zero-Official startup, lazy index loading
- Global install + project override + explicit disable + pinned version missing block + cross-project isolation
- Update check (no auto-switch, unreachable timeout handling), manual/offline upgrade, corrupt digest abort, one-click rollback
- User modification preservation on refresh & uninstall
- 2-quarter stable maintenance window (1.0.0 -> 1.1.0 -> 1.2.0-preview.1 -> 1.2.0 + old-line 1.1.4 patch)
- npm guard-no-publish safety gate
- U22 4 public interfaces compatibility baseline
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from evals.compat_baseline.verify_compat import verify_u22_baseline

ALL_7_CLIENTS = ["opencode", "dsh", "codex", "claude", "zcode", "kimi", "agy"]
TOP_4_WORKFLOWS = ["ub-workflow", "code-review", "kdebug", "community-delivery"]


def run_cli(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", str(UBBOT_ROOT / "bin" / "ubbot.js"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


class TestInstaller7ClientsAndLifecycle(unittest.TestCase):
    def version_source(self, out: Path, version: str) -> Path:
        packed = run_cli("pack-release", "--out", str(out), "--no-archive", "--version", version, "--json")
        self.assertEqual(packed.returncode, 0, packed.stdout + packed.stderr)
        payload = Path(json.loads(packed.stdout)["bundle_dir"]) / "payload"
        self.assertEqual(json.loads((payload / "package.json").read_bytes())["version"], version)
        return payload

    def test_three_channels_x_seven_clients_21_checks_and_consistency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # 1. Git channel install into sandbox home_git
            home_git = base / "home_git"
            r_git = run_cli("install", "--home", str(home_git), "--channel", "git", "--platform", "all", "--json")
            self.assertEqual(r_git.returncode, 0, r_git.stderr + r_git.stdout)
            d_git = json.loads(r_git.stdout)
            self.assertEqual(len(d_git["clients"]), 7)
            self.assertFalse(d_git["magpie_required"])

            # 2. Release offline bundle pack & offline install into home_rel
            rel_out = base / "rel_out"
            r_pack = run_cli("pack-release", "--out", str(rel_out), "--json")
            self.assertEqual(r_pack.returncode, 0, r_pack.stderr + r_pack.stdout)
            pack_data = json.loads(r_pack.stdout)
            archive = Path(pack_data["archive_path"])
            self.assertTrue(archive.is_file())

            home_rel = base / "home_rel"
            r_rel = run_cli(
                "install", "--home", str(home_rel), "--from-release", str(archive),
                "--offline", "--platform", "all", "--json",
            )
            self.assertEqual(r_rel.returncode, 0, r_rel.stderr + r_rel.stdout)
            d_rel = json.loads(r_rel.stdout)
            self.assertTrue(d_rel["offline"])
            self.assertEqual(len(d_rel["clients"]), 7)

            # 3. npm candidate tarball channel (pack via npm pack into temp dir, extract & install)
            npm_out = base / "npm_out"
            npm_out.mkdir()
            npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
            npm_cache = base / "npm_cache"
            npm_cache.mkdir()
            r_npm_pack = subprocess.run(
                [npm_cmd, "pack", str(UBBOT_ROOT), "--pack-destination", str(npm_out), "--cache", str(npm_cache)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            self.assertEqual(r_npm_pack.returncode, 0, r_npm_pack.stderr + r_npm_pack.stdout)
            tgz_files = list(npm_out.glob("*.tgz"))
            self.assertEqual(len(tgz_files), 1)
            npm_extracted = base / "npm_pkg"
            npm_extracted.mkdir()
            subprocess.run(["tar", "-xzf", str(tgz_files[0]), "-C", str(npm_extracted)], check=True)
            home_npm = base / "home_npm"
            r_npm = run_cli(
                "install", "--home", str(home_npm), "--channel", "npm",
                "--source", str(npm_extracted / "package"), "--platform", "all", "--json",
            )
            self.assertEqual(r_npm.returncode, 0, r_npm.stderr + r_npm.stdout)
            d_npm = json.loads(r_npm.stdout)
            self.assertEqual(len(d_npm["clients"]), 7)

            # Verify same-version file hash consistency across all 3 channels (21 checks = 3 x 7)
            ver = d_git["active_version"]
            m_git = json.loads((home_git / ".ubbot" / "versions" / ver / ".ubbot-version-manifest.json").read_text("utf-8"))
            m_rel = json.loads((home_rel / ".ubbot" / "versions" / ver / ".ubbot-version-manifest.json").read_text("utf-8"))
            m_npm = json.loads((home_npm / ".ubbot" / "versions" / ver / ".ubbot-version-manifest.json").read_text("utf-8"))
            self.assertEqual(m_git["files"], m_rel["files"])
            self.assertEqual(m_git["files"], m_npm["files"])

            # Verify 28 entrypoint combinations when all 4 top-level workflows are enabled (and W03 is NOT standalone)
            for wf in TOP_4_WORKFLOWS:
                r_en = run_cli("enable", wf, "--home", str(home_rel), "--platform", "all", "--json")
                self.assertEqual(r_en.returncode, 0, r_en.stderr)

            # Attempting to enable W03 standalone must be rejected
            r_w03 = run_cli("enable", "W03", "--home", str(home_rel), "--json")
            self.assertEqual(r_w03.returncode, 2)

            projected_entrypoints = 0
            for c_info in d_rel["clients"]:
                idx_file = Path(c_info["entry_dir"]) / ".ubbot-entrypoints-index.json"
                idx = json.loads(idx_file.read_text("utf-8"))
                self.assertTrue(idx["lazy_loading"])
                self.assertFalse(idx["magpie_required"])
                ids = sorted(e["id"] for e in idx["enabled_entrypoints"])
                self.assertEqual(ids, sorted(TOP_4_WORKFLOWS))
                # Verify lazy stub does NOT dump full skill manuals/knowledge
                for e in idx["enabled_entrypoints"]:
                    stub = Path(c_info["entry_dir"]) / e["stub_path"]
                    self.assertTrue(stub.is_file())
                    self.assertLess(stub.stat().st_size, 2048)
                    projected_entrypoints += 1
            self.assertEqual(projected_entrypoints, 28)

    def test_mixed_maturity_zero_official_and_project_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # Zero-Official first install: CLI + doctor work, 0 workflows auto-enabled
            home = base / "home"
            r = run_cli("install", "--home", str(home), "--json")
            self.assertEqual(r.returncode, 0)
            data = json.loads(r.stdout)
            self.assertEqual(data["official_default_workflows"], [])
            self.assertEqual(data["enabled_workflows"], [])

            # Mixed Official (W02 review) + Community (W03 recheck) synthetic payload
            mixed_src = self.version_source(base / "mixed", "1.0.0")
            lock_p = mixed_src / "catalog" / "lock.json"
            lock = json.loads(lock_p.read_text("utf-8"))
            for ep in lock["entrypoints"]:
                if ep["id"] == "code-review":
                    ep["maturity"] = "official"
                    ep["capabilities"]["review"]["maturity"] = "official"
                    ep["capabilities"]["recheck"]["maturity"] = "community"
            lock_p.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")

            home_mix = base / "home_mix"
            r_mix = run_cli("install", "--home", str(home_mix), "--source", str(mixed_src), "--version", "1.0.0", "--json")
            self.assertEqual(r_mix.returncode, 0, r_mix.stderr)
            dmix = json.loads(r_mix.stdout)
            self.assertEqual(dmix["enabled_workflows"], ["code-review"])

            # Project overrides: kernel pins 1.0.0 & disables code-review; umdk inherits global & enables kdebug
            proj_k = base / "kernel"
            proj_u = base / "umdk"
            proj_k.mkdir()
            proj_u.mkdir()
            (proj_k / ".ubbot").mkdir()
            (proj_k / ".ubbot" / "project.json").write_text(
                json.dumps({"schema_version": 1, "pinned_version": "1.0.0", "disable_workflows": ["code-review"]}),
                encoding="utf-8",
            )
            run_cli("enable", "kdebug", "--home", str(home_mix), "--project", str(proj_u), "--json")

            st_k = json.loads(run_cli("status", "--home", str(home_mix), "--project", str(proj_k), "--json").stdout)
            st_u = json.loads(run_cli("status", "--home", str(home_mix), "--project", str(proj_u), "--json").stdout)
            self.assertEqual(st_k["effective_config"]["enabled_workflows"], [])
            self.assertEqual(st_k["effective_config"]["version_source"], "project_pin")
            self.assertEqual(st_u["effective_config"]["enabled_workflows"], ["code-review", "kdebug"])
            self.assertEqual(st_u["effective_config"]["version_source"], "global")

            # Missing pinned version must return exit code 3 (BLOCKED), never silently switch
            proj_miss = base / "missing_pin"
            (proj_miss / ".ubbot").mkdir(parents=True)
            (proj_miss / ".ubbot" / "project.json").write_text(
                json.dumps({"schema_version": 1, "pinned_version": "9.9.9"}), encoding="utf-8"
            )
            r_miss = run_cli("status", "--home", str(home_mix), "--project", str(proj_miss), "--json")
            self.assertEqual(r_miss.returncode, 3)

    def test_upgrade_corrupt_abort_rollback_user_preservation_and_maintenance(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            home = base / "home"
            rel_dir = base / "releases"

            # Pack preview 1.0.0-preview.1 and stable 1.0.0
            p1 = json.loads(run_cli("pack-release", "--out", str(rel_dir), "--version", "1.0.0-preview.1", "--json").stdout)
            p2 = json.loads(run_cli("pack-release", "--out", str(rel_dir), "--version", "1.0.0", "--release-type", "quarterly_stable", "--json").stdout)

            # Install preview & enable ub-workflow
            self.assertEqual(run_cli("install", "--home", str(home), "--from-release", p1["archive_path"], "--offline", "--json").returncode, 0)
            self.assertEqual(run_cli("enable", "ub-workflow", "--home", str(home), "--json").returncode, 0)

            # User edits a managed stub in claude dir -> must be preserved on upgrade & uninstall
            claude_stub = home / ".claude" / "skills" / "ubbot-ub-workflow" / "SKILL.md"
            managed = claude_stub.read_bytes()
            claude_stub.write_text("# user custom edit\n", encoding="utf-8")

            # Corrupt release bundle (tamper a file inside unpacked bundle dir) -> upgrade must abort & keep 1.0.0-preview.1
            tampered_dir = base / "tampered"
            shutil.copytree(Path(p2["bundle_dir"]), tampered_dir)
            (tampered_dir / "payload" / "README.md").write_text("CORRUPTED", encoding="utf-8")
            r_corrupt = run_cli("upgrade", "--home", str(home), "--from-release", str(tampered_dir), "--json")
            self.assertEqual(r_corrupt.returncode, 1)
            self.assertIn("integrity check failed", json.loads(r_corrupt.stdout)["error"])
            st_after_fail = json.loads(run_cli("status", "--home", str(home), "--json").stdout)
            self.assertEqual(st_after_fail["effective_config"]["effective_version"], "1.0.0-preview.1")

            # Check-update timeout / offline must keep current version usable
            r_to = run_cli("check-update", "--home", str(home), "--simulate-network-timeout", "--json")
            self.assertEqual(r_to.returncode, 0)
            self.assertEqual(json.loads(r_to.stdout)["status"], "check_failed_unreachable")

            # Even a valid release cannot activate while the edited entry fails diagnostics.
            blocked = run_cli("upgrade", "--home", str(home), "--from-release", p2["archive_path"], "--offline", "--json")
            self.assertEqual(blocked.returncode, 1)
            self.assertIn("modified entrypoint", json.loads(blocked.stdout)["error"])
            self.assertEqual(claude_stub.read_text("utf-8"), "# user custom edit\n")
            self.assertEqual(json.loads((home / ".ubbot/config.json").read_bytes())["active_version"], "1.0.0-preview.1")

            # Once restored, upgrade succeeds and a subsequent edit survives rollback.
            claude_stub.write_bytes(managed)
            r_up = run_cli("upgrade", "--home", str(home), "--from-release", p2["archive_path"], "--offline", "--json")
            self.assertEqual(r_up.returncode, 0, r_up.stderr)
            self.assertEqual(json.loads(r_up.stdout)["active_version"], "1.0.0")
            self.assertIn("ub-workflow", json.loads(r_up.stdout)["enabled_workflows"])
            self.assertEqual(run_cli("doctor", "--home", str(home), "--json").returncode, 0)
            claude_stub.write_text("# user custom edit\n", encoding="utf-8")

            # Rollback back to 1.0.0-preview.1
            r_rb = run_cli("rollback", "--home", str(home), "--json")
            self.assertEqual(r_rb.returncode, 0)
            self.assertEqual(json.loads(r_rb.stdout)["active_version"], "1.0.0-preview.1")
            self.assertEqual(claude_stub.read_text("utf-8"), "# user custom edit\n")

            # Uninstall preserves user-modified stub and project data
            r_un = run_cli("uninstall", "--home", str(home), "--json")
            self.assertEqual(r_un.returncode, 0)
            self.assertTrue(claude_stub.is_file())
            self.assertEqual(claude_stub.read_text("utf-8"), "# user custom edit\n")

            # 2-quarter maintenance window check (U21): 1.0.0, 1.1.3, 1.1.4, 1.2.0-preview.1, 1.2.0
            reg_file = base / "registry.json"
            reg_file.write_text(json.dumps({
                "releases": [
                    {"version": "1.0.0", "release_type": "quarterly_stable", "quarter": "2026-Q4"},
                    {"version": "1.1.0", "release_type": "quarterly_stable", "quarter": "2027-Q1"},
                    {"version": "1.1.3", "release_type": "patch", "quarter": "2027-Q1"},
                    {"version": "1.2.0-preview.1", "release_type": "monthly_preview", "quarter": "2027-Q2"},
                    {"version": "1.2.0", "release_type": "quarterly_stable", "quarter": "2027-Q2"},
                    {"version": "1.1.4", "release_type": "patch", "quarter": "2027-Q1"},
                ]
            }), encoding="utf-8")
            # Install 1.1.3 in fresh sandbox and check update advice
            home_113 = base / "home_113"
            source = self.version_source(rel_dir, "1.1.3")
            installed = run_cli("install", "--home", str(home_113), "--source", str(source),
                                "--version", "1.1.3", "--json")
            self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
            self.assertEqual(json.loads(installed.stdout)["active_version"], "1.1.3")
            chk = json.loads(run_cli("check-update", "--home", str(home_113), "--registry-file", str(reg_file), "--json").stdout)
            self.assertEqual(chk["maintained_lines"], ["1.2", "1.1"])
            self.assertEqual(chk["dist_tags"]["latest"], "1.2.0")  # old-line 1.1.4 does NOT replace 1.2.0!
            self.assertEqual(chk["same_line_patch_available"], "1.1.4")
            self.assertEqual(chk["cross_quarter_latest_stable"], "1.2.0")
            self.assertFalse(chk["auto_switched"])

    def test_guard_no_publish_blocks_without_flag(self) -> None:
        r = subprocess.run(
            ["node", str(UBBOT_ROOT / "installer" / "guard-no-publish.js")],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertNotEqual(r.returncode, 0)

    def test_u22_public_interface_baseline(self) -> None:
        res = verify_u22_baseline()
        self.assertTrue(res["ok"])


if __name__ == "__main__":
    unittest.main()
