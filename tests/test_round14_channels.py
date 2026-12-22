# SPDX-License-Identifier: MulanPSL-2.0
"""Offline regressions for shared dispatchers and versioned stage dependencies."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
INDEX = ".ubbot-entrypoints-index.json"
NEXT = "2.5.0-preview.8"


def snapshot(*roots):
    return {p: hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None
            for root in roots for p in root.rglob("*")}


def route(folder):
    index = json.loads((folder / INDEX).read_bytes())
    entry, = index["enabled_entrypoints"]
    return entry["resolver_argv"]


class ChannelActivation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="channel14-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "user home"
        self.project = self.base / "kernel"
        self.store = self.home / ".ubbot"
        self.home.mkdir()
        self.project.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                        XDG_CONFIG_HOME=str(self.home / ".config"), npm_config_offline="true",
                        PYTHONDONTWRITEBYTECODE="1")

    def invoke(self, argv, project=False, code=0):
        p = subprocess.run(argv, cwd=self.project if project else self.base,
                           capture_output=True, env=self.env, timeout=120)
        self.assertEqual(p.returncode, code, (p.stdout, p.stderr))
        return json.loads(p.stdout)

    def cli(self, *args, clients=None, project=False, code=0, preload=None):
        argv = ["node"]
        if preload:
            argv += ["--require", preload]
        argv += [ROOT / "bin/ubbot.js", *args, "--home", self.home, "--json"]
        if clients:
            argv += ["--platform", clients]
        if project:
            argv += ["--project", self.project]
        return self.invoke(argv, project, code)

    def start(self, clients, workflow):
        current = self.cli("install", clients=clients)["active_version"]
        self.cli("enable", workflow, clients=clients)
        packed = self.cli("pack-release", "--no-archive", "--version", NEXT, "--out", self.base / "packages")
        return current, Path(packed["bundle_dir"]) / "payload"

    def test_project_switch_checks_inherited_entries_without_writing_home_projections(self):
        first, source = self.start("codex,opencode,kimi", "W04")
        self.cli("install", project=True, clients="kimi")
        inherited = self.home / ".config/opencode/skills"
        local = self.project / ".kimi/skills"
        cached = route(inherited)
        for path in (inherited / "ubbot-kdebug/SKILL.md", self.home / ".kimi/skills" / INDEX):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(b"personal preferences\n")
                before = snapshot(self.home, self.project)
                self.cli("doctor", project=True, code=1)
                self.cli("upgrade", "--source", source, clients="codex", project=True, code=1)
                self.assertEqual(snapshot(self.home, self.project), before)
                path.write_bytes(original)

        shared = [self.home / d for d in (".config", ".codex", ".kimi")]
        before = snapshot(*shared, self.store / "state")
        config = (self.store / "config.json").read_bytes()
        self.cli("upgrade", "--source", source, clients="codex", project=True)
        self.assertEqual(before, snapshot(*shared, self.store / "state"))
        self.assertEqual(config, (self.store / "config.json").read_bytes())
        self.assertFalse((self.project / ".opencode").exists())
        self.assertIn(NEXT, Path(route(local)[1]).parts)
        self.assertEqual(self.invoke(cached, project=True)["effective_version"], NEXT)
        self.assertEqual(self.invoke(cached)["effective_version"], first)
        self.cli("doctor", project=True)

    def test_subset_upgrade_and_rollback_refresh_registered_clients_atomically(self):
        first, source = self.start("dsh,claude-code", "W05")
        self.cli("install", "--version", first, clients="dsh", project=True)
        project = snapshot(self.project)
        omitted = self.home / ".claude/skills"
        cached = route(omitted)
        gate = self.base / "fail.cjs"
        gate.write_text("""
const fs = require('fs');
const rename = fs.renameSync;
fs.renameSync = (src, dest) => {
  if (dest === %s) {
    fs.renameSync = rename;
    throw new Error('retained client rename failed');
  }
  return rename(src, dest);
};
""" % json.dumps(str(omitted / INDEX)), "utf-8")
        before = snapshot(self.home, self.project)
        error = self.cli("upgrade", "--source", source, clients="dsh", code=1, preload=gate)
        self.assertIn("retained client rename failed", error["error"])
        self.assertEqual(snapshot(self.home, self.project), before)
        for args, expected in ((("upgrade", "--source", source), NEXT), (("rollback",), first)):
            result = self.cli(*args, clients="dsh")
            self.assertEqual({c["client"] for c in result["clients"]}, {"dsh", "claude"})
            self.assertIn(expected, Path(route(omitted)[1]).parts)
            self.assertEqual(self.invoke(cached)["effective_version"], expected)
            self.assertEqual(self.invoke(route(omitted), project=True)["effective_version"], first)
            self.assertEqual(snapshot(self.project), project)
            self.cli("doctor")

    def test_stage_and_reused_dependencies_are_scoped_to_the_selected_version(self):
        first, source = self.start("z-code", "W01")
        self.cli("install", "--version", first, clients="zcode", project=True)
        self.cli("upgrade", "--source", source, clients="zcode")
        argv = route(self.home / ".zcode/skills")
        root = self.store / "versions" / first
        for rel in ("agents/ub-develop.md", "agents/ub-verify.md", "skills/code-review/SKILL.md",
                    "agents/code-reviewer.md", "workflows/code-review/manifest.yaml"):
            with self.subTest(dependency=rel):
                dep = root / rel
                saved = dep.read_bytes()
                if rel == "agents/ub-verify.md":
                    dep.write_bytes(saved + b"\nchanged\n")
                else:
                    dep.unlink()
                before = snapshot(self.home, self.project)
                self.assertIn(rel, self.invoke(argv, project=True, code=3)["error"])
                self.cli("doctor", project=True, code=1)
                result = self.cli("check-update", "--offline", project=True, code=3)
                self.assertFalse(result["current_usable"])
                self.assertIn(rel, result["error"])
                self.assertEqual(self.invoke(argv)["effective_version"], NEXT)
                self.cli("rollback", clients="zcode", code=3)
                self.assertEqual(before, snapshot(self.home, self.project))
                dep.write_bytes(saved)
        (root / "skills/openeuler-iso-install/SKILL.md").unlink()
        (root / "skills/kp-code-review-kernel/SKILL.md").unlink()
        self.assertEqual(self.invoke(argv, project=True)["effective_version"], first)
        self.assertTrue(self.cli("check-update", "--offline", project=True)["current_usable"])
        self.cli("doctor", project=True)
        self.cli("resolve-entry", "W02", project=True, code=3)

    def test_incomplete_staged_workflow_blocks_activation_but_not_unrelated_workflows(self):
        _, source = self.start("agy", "W01")
        dep = "agents/ub-design.md"
        (source / dep).unlink()
        before = snapshot(self.home)
        blocked = self.cli("upgrade", "--source", source, clients="agy", code=3)
        self.assertIn(dep, blocked["error"])
        self.assertEqual(before, snapshot(self.home))
        self.cli("disable", "W01", clients="agy")
        self.cli("enable", "W02", clients="agy")
        self.cli("upgrade", "--source", source, clients="agy")
        self.cli("doctor")
        before = snapshot(self.home)
        self.cli("enable", "W01", clients="agy", code=3)
        self.assertEqual(before, snapshot(self.home))


if __name__ == "__main__":
    unittest.main()
