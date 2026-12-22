# SPDX-License-Identifier: MulanPSL-2.0
"""Offline CLI regressions for package identity and activation prerequisites."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CURRENT = json.loads((ROOT / "package.json").read_bytes())["version"]
OTHER = "2.4.0-preview.7"


def read(path):
    return json.loads(path.read_bytes())


def snapshot(*roots):
    return {p: hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None
            for root in roots for p in root.rglob("*")}


class Channels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="channels-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "user home"
        self.project = self.base / "project"
        self.versions = self.home / ".ubbot/versions"
        self.home.mkdir()
        self.project.mkdir()

    def cli(self, *args, code=0, project=False, clients="codex"):
        argv = ["node", ROOT / "bin/ubbot.js", *args, "--home", self.home, "--platform", clients, "--json"]
        if project:
            argv += ["--project", self.project]
        result = subprocess.run(argv, cwd=self.base, capture_output=True, timeout=120,
                                env={**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                                     "npm_config_offline": "true", "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def bundle(self):
        packed = self.cli("pack-release", "--out", self.base / "packages", "--version", OTHER, "--no-archive")
        folder = Path(packed["bundle_dir"])
        self.assertEqual(read(folder / "payload/package.json")["version"], OTHER)
        return folder

    def test_version_is_a_constraint_for_install_upgrade_and_project_import(self):
        source = self.bundle() / "payload"
        self.cli("install", "--version", CURRENT)
        self.cli("enable", "W04")
        pin = self.project / ".ubbot/project.json"
        pin.parent.mkdir()
        pin.write_text(json.dumps({"pinned_version": OTHER}), "utf-8")
        before = snapshot(self.home, self.project)
        for channel in ("git", "npm"):
            for action, project in (("install", False), ("upgrade", False), ("install", True)):
                with self.subTest(channel=channel, action=action, project=project):
                    error = self.cli(action, "--channel", channel, "--version", OTHER, project=project, code=3)
                    self.assertIn(CURRENT, error["error"])
                    self.assertIn(OTHER, error["error"])
                    self.assertEqual(snapshot(self.home, self.project), before)
        self.cli("install", "--source", source, "--version", CURRENT, code=3)
        self.assertEqual(snapshot(self.home, self.project), before)
        self.cli("install", "--channel", "npm", "--source", source, "--version", OTHER, project=True)
        self.assertEqual(read(self.versions / OTHER / "package.json")["version"], OTHER)
        self.assertEqual(self.cli("resolve-entry", "W04", project=True)["effective_version"], OTHER)
        self.assertEqual(self.cli("resolve-entry", "W04")["effective_version"], CURRENT)

    def test_offline_manifest_package_and_request_must_agree(self):
        bundle = self.bundle()
        args = ("--from-release", bundle, "--offline")
        before = snapshot(self.home, self.project)
        for project in (False, True):
            self.cli("install", *args, "--version", CURRENT, project=project, code=3)
            self.assertEqual(snapshot(self.home, self.project), before)
        # The file digests still match, but the manifest identifies another version.
        manifest = bundle / "release-manifest.json"
        original = manifest.read_bytes()
        manifest.write_text(json.dumps({**read(manifest), "version": CURRENT}), "utf-8")
        for request in ((), ("--version", CURRENT)):
            failure = self.cli("install", *args, *request, code=1)
            self.assertIn("package.json", failure["error"])
            self.assertEqual(snapshot(self.home, self.project), before)
        manifest.write_bytes(original)
        installed = self.cli("install", *args, "--version", OTHER)
        self.assertEqual(installed["active_version"], OTHER)
        self.assertEqual(installed["channel"], "release_offline")

    def test_legacy_relabelled_store_cannot_satisfy_pin_or_rollback(self):
        self.cli("install")
        self.cli("enable", "W05")
        old = self.versions / OTHER
        shutil.copytree(self.versions / CURRENT, old)
        manifest = old / ".ubbot-version-manifest.json"
        manifest.write_text(json.dumps({**read(manifest), "version": OTHER}), "utf-8")
        pin = self.project / ".ubbot/project.json"
        pin.parent.mkdir()
        pin.write_text(json.dumps({"pinned_version": OTHER}), "utf-8")
        before = snapshot(self.home, self.project)
        for cmd in (("install", "--version", OTHER), ("resolve-entry", "W05"), ("doctor",)):
            self.assertEqual(self.cli(*cmd, project=True, code=3)["status"], "blocked")
        self.assertFalse(self.cli("check-update", "--offline", project=True, code=3)["current_usable"])
        self.cli("rollback", "--version", OTHER, code=3)
        self.assertEqual(snapshot(self.home, self.project), before)
        self.assertEqual(self.cli("resolve-entry", "W05")["effective_version"], CURRENT)

    def test_update_checks_only_effective_workflow_dependencies(self):
        self.cli("install")
        self.cli("enable", "W04")
        self.cli("enable", "W05", project=True)
        registry = self.base / "local.json"
        registry.write_text(json.dumps({"releases": []}), "utf-8")
        root = self.versions / CURRENT
        for rel, options in (("skills/ub-patch/SKILL.md", ("--offline",)),
                             ("agents/delivery-steward.md", ("--simulate-network-timeout",)),
                             ("workflows/community-delivery/manifest.yaml", ("--registry-file", registry))):
            with self.subTest(dependency=rel):
                dependency = root / rel
                original = dependency.read_bytes()
                if rel.startswith("skills/"):
                    dependency.unlink()
                else:
                    dependency.write_bytes(original + b"\nchanged\n")
                before = snapshot(self.home, self.project)
                blocked = self.cli("check-update", *options, project=True, code=3)
                self.assertEqual(blocked["status"], "blocked")
                self.assertIn(rel, blocked["error"])
                for key in ("current_usable", "auto_downloaded", "auto_switched"):
                    self.assertIs(blocked[key], False)
                self.assertTrue(self.cli("check-update", *options)["current_usable"])
                self.assertEqual(snapshot(self.home, self.project), before)
                dependency.write_bytes(original)
                self.assertTrue(self.cli("check-update", *options, project=True)["current_usable"])

    def test_edited_later_client_aborts_global_and_project_switch(self):
        clients = "kimi,claude"
        self.cli("install", clients=clients)
        self.cli("enable", "W04", clients=clients)
        self.cli("install", project=True, clients=clients)
        source = self.bundle() / "payload"
        for project, root in ((True, self.project), (False, self.home)):
            stub = root / ".claude/skills/ubbot-kdebug/SKILL.md"
            original = stub.read_bytes()
            stub.write_bytes(b"local notes\r\n")
            self.cli("doctor", project=project, clients=clients, code=1)
            before = snapshot(self.home, self.project)
            error = self.cli("install", "--source", source, project=project, clients=clients, code=1)
            self.assertIn(str(stub), error["error"])
            self.assertEqual(snapshot(self.home, self.project), before)
            # An omitted client still follows the changed project pin or global version.
            error = self.cli("upgrade", "--source", source, project=project, clients="kimi", code=1)
            self.assertIn("claude", error["error"])
            self.assertEqual(snapshot(self.home, self.project), before)
            if project:
                pin = self.project / ".ubbot/project.json"
                pin.parent.mkdir(exist_ok=True)
                pin.write_text(json.dumps({"pinned_version": OTHER}), "utf-8")
                pinned = snapshot(self.home, self.project)
                self.cli("install", "--source", source, project=True, clients=clients, code=1)
                self.assertEqual(snapshot(self.home, self.project), pinned)
                pin.unlink()
            stub.write_bytes(original)
        self.cli("upgrade", "--source", source, clients=clients)
        self.assertEqual(self.cli("doctor", clients=clients)["status"], "ok")
        self.assertEqual(self.cli("rollback", clients=clients)["active_version"], CURRENT)


if __name__ == "__main__":
    unittest.main()
