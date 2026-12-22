# SPDX-License-Identifier: MulanPSL-2.0
"""Exercise the installed dispatch commands and filesystem transitions offline."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INDEX = ".ubbot-entrypoints-index.json"
CLIENTS = {"opencode", "dsh", "codex", "claude", "zcode", "kimi", "agy"}


def read(file):
    return json.loads(file.read_bytes())


def snapshot(root):
    return {p.relative_to(root): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            for p in root.rglob("*")}


class Installation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="dispatch-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "user home"
        self.store = self.home / ".ubbot"
        self.a, self.b = self.root / "alpha", self.root / "beta"
        for directory in self.home, self.a, self.b:
            directory.mkdir()
        self.conf = self.a / ".ubbot/project.json"

    def run_node(self, args, cwd, code):
        result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=120,
                                env={**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                                     "npm_config_offline": "true", "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(result.returncode, code, (result.stderr, result.stdout))
        return json.loads(result.stdout)

    def cli(self, *args, project=None, platform=None, code=0, preload=None):
        command = ["node"]
        if preload:
            command += ["--require", preload]
        command += [ROOT / "bin/ubbot.js", *args, "--home", self.home, "--json"]
        if project:
            command += ["--project", project]
        if platform:
            command += ["--platform", platform]
        return self.run_node(command, project or self.root, code)

    def version_args(self, version):
        release = self.cli("pack-release", "--out", self.root / "packages",
                           "--no-archive", "--version", version)
        source = Path(release["bundle_dir"]) / "payload"
        self.assertEqual(read(source / "package.json")["version"], version)
        return "--version", version, "--source", source

    def commands(self, response, workflow, scope):
        commands = {}
        for client in response["clients"]:
            directory = Path(client["entry_dir"])
            self.assertTrue(directory.is_relative_to(scope))
            index = read(directory / INDEX)
            self.assertEqual(index["client"], client["client"])
            entry, = [e for e in index["enabled_entrypoints"] if e["id"] == workflow]
            stub = directory / entry["stub_path"]
            self.assertLess(stub.stat().st_size, 2048)
            command = shlex.split(stub.read_text("utf-8").split("```sh\n")[1].splitlines()[0])
            self.assertEqual(command, entry["resolver_argv"])
            self.assertTrue(Path(command[1]).is_relative_to(self.store / "versions"))
            commands[client["client"]] = command
        return commands

    def test_project_only_toggle_and_inherited_entry_all_clients(self):
        self.cli("install", platform="all")
        original = snapshot(self.home)
        response = self.cli("enable", "review", project=self.a)
        local = self.commands(response, "code-review", self.a)
        self.assertEqual(set(local), CLIENTS)
        nested = self.a / "src"
        nested.mkdir()
        for client, command in local.items():
            with self.subTest(client=client):
                selected = self.run_node(command, nested, 0)
                self.assertEqual(selected["project"], str(self.a))
                self.assertEqual(selected["workflow_id"], "code-review")
                self.assertEqual(selected["manifest"], Path(selected["manifest_path"]).read_bytes().decode())
                self.assertIn("recheck", selected["capabilities"])
        self.run_node(local["codex"], self.b, 3)
        self.cli("install", project=self.a)
        self.assertEqual(original, snapshot(self.home))
        self.cli("install")
        self.run_node(local["opencode"], nested, 0)
        self.cli("enable", "W03", project=self.a, code=2)
        global_entries = self.commands(self.cli("enable", "W02"), "code-review", self.home)
        original = snapshot(self.home)
        self.cli("disable", "code-review", project=self.a)
        self.cli("install", project=self.a)
        self.assertFalse(list(self.a.rglob("ubbot-code-review/SKILL.md")))
        self.assertEqual(original, snapshot(self.home))
        for command in global_entries.values():
            self.run_node(command, nested, 3)
        self.run_node(local["kimi"], nested, 3)
        self.run_node(global_entries["agy"], self.b, 0)
        self.conf.unlink()
        self.run_node(global_entries["claude"], self.a, 0)

    def test_pin_selects_actual_manifest_and_catalog_across_switches(self):
        first = self.cli("install")["active_version"]
        old = self.commands(self.cli("enable", "troubleshooting"), "kdebug", self.home)
        self.conf.parent.mkdir()
        self.conf.write_text(json.dumps({"pinned_version": first, "module_params": {"team": "A"}}), "utf-8")
        local = self.commands(self.cli("enable", "W04", project=self.a), "kdebug", self.a)
        second = "2.7.1"
        args = self.version_args(second)
        source = args[-1]
        manifest = source / "workflows/kdebug/manifest.yaml"
        manifest.write_bytes(manifest.read_bytes() + b"\n# later release\n")
        lock = source / "catalog/lock.json"
        data = read(lock)
        item = next(w for w in data["entrypoints"] if w["id"] == "kdebug")
        item.update(maturity="official", manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest())
        lock.write_text(json.dumps(data), "utf-8")
        upgraded = self.cli("upgrade", *args)
        current = self.commands(upgraded, "kdebug", self.home)
        for client in CLIENTS:
            pinned = self.run_node(current[client], self.a, 0)
            self.assertEqual(pinned["effective_version"], first)
            self.assertEqual(pinned["module_params"]["team"], "A")
            self.assertEqual(pinned["maturity"], "community")
            self.assertNotIn("later release", pinned["manifest"])
            for file in (pinned["agent_path"], pinned["manifest_path"], *pinned["skill_paths"].values()):
                self.assertTrue(Path(file).is_relative_to(self.store / "versions" / first))
            inherited = self.run_node(old[client], self.b, 0)
            self.assertEqual(inherited["effective_version"], second)
            self.assertEqual(inherited["maturity"], "official")
            self.assertNotIn("team", inherited["module_params"])
            self.assertIn("later release", inherited["manifest"])
        self.assertEqual(self.cli("install", project=self.a)["active_version"], first)
        self.assertEqual(self.cli("catalog", "--all", project=self.a)["official_count"], 0)
        self.assertEqual(self.cli("catalog", "--all", project=self.b)["official_count"], 1)
        report = self.cli("doctor", project=self.a)
        for row in report["clients"]:
            self.assertEqual(row["global_projection"]["version"], second)
            self.assertEqual(row["resolved_entrypoints"][0]["version"], first)
        self.conf.unlink()
        self.assertIn("later release", self.run_node(local["zcode"], self.a, 0)["manifest"])
        self.cli("rollback")
        self.assertEqual(self.run_node(current["dsh"], self.b, 0)["effective_version"], first)

    def test_missing_and_incomplete_pin_never_use_bundled_defaults(self):
        self.cli("install", platform="kimi")
        self.assertEqual(self.cli("doctor")["status"], "ok")
        self.cli("enable", "W01", platform="kimi")
        self.conf.parent.mkdir()
        target = "3.2.0-preview.6"
        self.conf.write_text(json.dumps({"pinned_version": target}), "utf-8")
        original = self.conf.read_bytes()
        for incomplete in (False, True):
            if incomplete:
                (self.store / "versions" / target).mkdir()
            for args in (("status",), ("doctor",), ("catalog", "--all"), ("catalog",),
                         ("check-update", "--offline"), ("check-update", "--registry-file", "absent.json"),
                         ("resolve-entry", "W01"), ("enable", "delivery"), ("disable", "W01")):
                with self.subTest(args=args, incomplete=incomplete):
                    answer = self.cli(*args, project=self.a, platform="kimi", code=3)
                    self.assertEqual(answer["status"], "blocked")
                    self.assertNotIn("entrypoints", answer)
                    if args[0] == "check-update":
                        self.assertFalse(answer["current_usable"])
                        self.assertFalse(answer["auto_switched"])
                    self.assertEqual(self.conf.read_bytes(), original)
        self.assertTrue(self.cli("check-update", "--offline", project=self.b)["current_usable"])

    def test_project_import_and_cleanup_are_scoped(self):
        active = self.cli("install", platform="codex")["active_version"]
        config = self.store / "config.json"
        original = config.read_bytes()
        self.conf.parent.mkdir()
        self.conf.write_text(json.dumps({"enable_workflows": ["community-delivery"]}), "utf-8")
        installed = self.cli("install", *self.version_args("2.1.7"), project=self.a, platform="codex")
        command = self.commands(installed, "community-delivery", self.a)["codex"]
        self.assertEqual(self.run_node(command, self.a, 0)["effective_version"], "2.1.7")
        self.assertIn("2.1.7", self.cli("status", project=self.a)["installed_versions"])
        self.assertEqual(self.cli("status", project=self.b)["effective_config"]["effective_version"], active)
        self.assertEqual(original, config.read_bytes())
        self.assertFalse((self.store / "state/install-history.json").exists())
        self.cli("install", *self.version_args("2.1.8"), project=self.a, platform="codex", code=3)
        self.assertFalse((self.store / "versions/2.1.8").exists())
        before = snapshot(self.home)
        self.cli("uninstall", "--purge", project=self.a, code=2)
        self.cli("uninstall", project=self.a)
        self.assertFalse(list(self.a.rglob("SKILL.md")))
        self.assertEqual(snapshot(self.home), before)

    def test_explicit_current_version_and_dispatcher_health(self):
        first = self.cli("install", platform="opencode")["active_version"]
        self.cli("enable", "W01", platform="opencode")
        self.cli("install", "--version", first, project=self.a, platform="opencode")
        second = "2.3.4"
        updated = self.cli("upgrade", *self.version_args(second), platform="opencode")
        command = self.commands(updated, "ub-workflow", self.home)["opencode"]
        self.assertEqual(self.run_node(command, self.a, 0)["effective_version"], first)
        report = self.cli("doctor", project=self.a)
        self.assertEqual([c["id"] for c in report["clients"] if c["resolved_entrypoints"]], ["opencode"])
        # A good project pin cannot repair the CLI embedded in a different
        # global projection. Doctor must verify both sides of this route.
        (self.store / "versions" / second / "installer/platforms.js").unlink()
        broken = self.cli("doctor", project=self.a, platform="opencode", code=1)
        client, = broken["clients"]
        self.assertFalse(client["projected"])
        self.assertTrue(client["global_projection"]["errors"])
        self.assertFalse(client["project_projection"]["errors"])
        self.assertEqual(self.cli("status", project=self.a)["effective_config"]["effective_version"], first)
        self.cli("status", project=self.b, code=3)

    def test_second_client_conflict_and_retry_in_both_directions(self):
        first = self.cli("install", platform="codex")["active_version"]
        self.cli("enable", "W05", platform="codex")
        obstacle = self.home / ".claude/skills"
        obstacle.parent.mkdir()
        second = "1.4.2"
        for args, target in ((("upgrade", *self.version_args(second)), second), (("rollback",), first)):
            obstacle.write_bytes(b"user notes")
            before = snapshot(self.home)
            self.cli(*args, platform="codex,claude-code", code=1)
            self.assertEqual(snapshot(self.home), before)
            report = self.cli("doctor", platform="codex,claude", code=1)
            self.assertEqual(report["status"], "failed")
            self.assertTrue(report["clients"][0]["projected"])
            self.assertFalse(report["clients"][1]["projected"])
            obstacle.unlink()
            self.assertEqual(self.cli(*args, platform="codex")["active_version"], target)
        self.cli("rollback", code=3)

    def test_publication_failure_restores_payload_history_projections_and_config(self):
        # Fail one destination rename after earlier publishes, including a retry
        # with the same version name. No production fault-injection flags.
        platforms = "opencode,claude,kimi"
        self.cli("install", platform=platforms)
        self.cli("enable", "W01", platform=platforms)
        current = self.version_args("1.3.0")
        later = self.version_args("1.4.1")
        self.cli("upgrade", *current, platform=platforms)
        gate = self.root / "fail-once.cjs"
        for args, dest in (
            (("upgrade", *later), self.home / ".claude/skills" / INDEX),
            (("upgrade", *later), self.store / "config.json"),
            (("install", *current), self.store / "config.json"),
            (("rollback",), self.home / ".kimi/skills/.ubbot-install-manifest.json"),
            (("rollback",), self.store / "config.json"),
        ):
            with self.subTest(args=args, dest=dest):
                gate.write_text("""
const fs = require('fs');
const rename = fs.renameSync;
fs.renameSync = (from, to) => {
  if (to === %s) {
    fs.renameSync = rename;
    throw new Error('scheduled rename failure');
  }
  return rename(from, to);
};
""" % json.dumps(str(dest)), "utf-8")
                before = snapshot(self.home)
                failure = self.cli(*args, platform=platforms, preload=gate, code=1)
                self.assertIn("scheduled rename failure", failure["error"])
                self.assertEqual(snapshot(self.home), before)
        self.cli("doctor", platform=platforms)
        self.cli("rollback", platform=platforms)

    def test_user_edits_missing_stubs_and_failed_project_toggle(self):
        platforms = "zcode,agy"
        self.cli("install", platform=platforms)
        enabled = self.cli("enable", "ub-entry", platform=platforms)
        dirs = [Path(c["entry_dir"]) for c in enabled["clients"]]
        stub = dirs[0] / "ubbot-ub-workflow/SKILL.md"
        managed = stub.read_bytes()
        stub.write_bytes(b"my custom instructions")
        later = self.version_args("1.9.0")
        before = snapshot(self.home)
        failure = self.cli("upgrade", *later, platform=platforms, code=1)
        self.assertIn("modified entrypoint", failure["error"])
        self.assertEqual(snapshot(self.home), before)
        refresh = self.cli("install", platform=platforms)
        self.assertIn("ubbot-ub-workflow/SKILL.md", refresh["clients"][0]["preserved_user_files"])
        self.assertEqual(stub.read_bytes(), b"my custom instructions")
        diagnosis = self.cli("doctor", platform=platforms, code=1)
        self.assertFalse(diagnosis["clients"][0]["projected"])
        self.assertTrue(diagnosis["clients"][1]["projected"])
        stub.write_bytes(managed)
        self.assertEqual(self.cli("upgrade", *later, platform=platforms)["active_version"], "1.9.0")
        stub.write_bytes(b"my custom instructions")
        rollback = self.cli("rollback", platform=platforms)
        self.assertIn("ubbot-ub-workflow/SKILL.md", rollback["clients"][0]["preserved_user_files"])
        self.assertEqual(stub.read_bytes(), b"my custom instructions")
        stub.write_bytes(managed)
        self.assertEqual(self.cli("doctor", platform=platforms)["status"], "ok")
        (dirs[1] / "ubbot-ub-workflow/SKILL.md").unlink()
        self.cli("doctor", platform="agy", code=1)
        (dirs[1] / INDEX).write_bytes(b"my index")
        self.cli("doctor", platform="agy", code=1)
        before = snapshot(self.home)
        failure = self.cli("upgrade", *self.version_args("1.9.1"), platform=platforms, code=1)
        self.assertIn("modified client index", failure["error"])
        self.assertEqual(snapshot(self.home), before)
        stub.write_bytes(b"my custom instructions")
        before = snapshot(self.home)
        obstacle = self.a / ".agents/skills"
        obstacle.parent.mkdir()
        obstacle.write_bytes(b"user file")
        project_before = snapshot(self.a)
        self.cli("enable", "W04", project=self.a, platform=platforms, code=1)
        self.assertEqual(project_before, snapshot(self.a))
        self.assertEqual(snapshot(self.home), before)
        self.cli("uninstall", platform=platforms)
        self.assertEqual(stub.read_bytes(), b"my custom instructions")
        self.assertEqual((dirs[1] / INDEX).read_bytes(), b"my index")


if __name__ == "__main__":
    unittest.main()
