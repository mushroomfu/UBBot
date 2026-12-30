"""Opt-in integration with the public CLI, installed component and read-only fixture."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from .adapter import HERE, issue
    from .witness import _verify_witness
else:
    from adapter import HERE, issue
    from witness import _verify_witness


PRODUCT = HERE.parents[1]
SESSION = "offline-review"
FIXED = ("environment.json", "fixture/existing_findings.json",
         *(f"fixture/revisions/{version}/{name}" for version in ("v1", "v2")
           for name in ("controller.c", "sysfs.c")))


def read(path):
    return json.loads(path.read_bytes())


class InstalledWitness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if cls.task.name != "TASK-P1-019":
            raise ValueError("expected public TASK-P1-019")
        cls.reads = {name: hashlib.sha256((cls.task / name).read_bytes()).hexdigest()
                     for name in FIXED}
        cls.meta = read(cls.task / FIXED[1])
        tmp = tempfile.TemporaryDirectory(dir=HERE)
        cls.addClassCleanup(tmp.cleanup)
        cls.home = Path(tmp.name)
        project = cls.home / "project"
        project.mkdir()
        env = patch.dict(os.environ, TMPDIR=tmp.name, TEMP=tmp.name, TMP=tmp.name,
                         NODE_OPTIONS="", PYTHONPATH="", PYTHONNOUSERSITE="1")
        env.start()
        cls.addClassCleanup(env.stop)

        def cli(*args):
            # Disable the installer's optional Git metadata lookup before loading it.
            launch = ("require('node:child_process').spawnSync = () => {throw Error('offline')};"
                      "require(process.argv[1])")
            proc = subprocess.run(
                ["node", "-e", launch, str(PRODUCT / "bin/ubbot.js"), *args,
                 "--home", str(cls.home), "--offline", "--json"],
                cwd=project, capture_output=True, timeout=60)
            if proc.returncode:
                raise RuntimeError((proc.stderr + proc.stdout).decode(errors="replace"))
            return json.loads(proc.stdout)

        cli("install", "--platform", "codex")
        cli("enable", "code-review", "--project", str(project))
        route = cli("resolve-entry", "code-review", "--project", str(project))
        cls.payload = Path(route["payload_root"]).resolve(strict=True)
        if route["workflow_code"] != "W02" or not cls.payload.is_relative_to(cls.home):
            raise RuntimeError("unexpected installed route")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=self.home)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.out = self.base / "evidence"

    def run_issue(self, sid=SESSION, *, reads=None, payload=None, out=None):
        return issue(self.task, payload or self.payload, out or self.out, sid,
                     self.reads if reads is None else reads, scratch=self.base)

    def test_installed_component_and_binding(self):
        result = self.run_issue()
        self.assertEqual(set(result), {"bound_opaque_id", "target_version", "excluded_author_session_id",
                                       "recheck_session_id", "session_challenge", "v2_tree_sha256",
                                       "read_v2_files_sha256", "runner_binding_sha256"})
        self.assertEqual(result, read(self.out / "delivered-receipt.json"))
        report = read(self.out / "component.json")
        full = read(self.out / "witness.json")
        self.assertEqual(result, {k: full[k] for k in result})
        self.assertEqual(report["execution_mode"], "independent_recheck")
        for key in ("source_bundle_verified", "session_receipt_verified", "independent_session", "patch_valid"):
            self.assertIs(report[key], True)
        receipt = report["session_receipt"]
        self.assertNotEqual(receipt["worker_pid"], os.getpid())
        self.assertEqual(receipt["source_root"], str(self.task / "fixture"))
        files = {p.removeprefix("fixture/revisions/v2/"): d for p, d in self.reads.items()
                 if p.startswith("fixture/revisions/v2/")}
        context = (self.task.name, read(self.task / FIXED[0])["session_challenge"], SESSION,
                   self.meta["prior_author_session_id"], self.meta["current_target_version"],
                   receipt["source_tree_sha256"]["v2"], files)
        _verify_witness(full, *context)
        for key in result:
            with self.subTest(field=key), self.assertRaisesRegex(RuntimeError, "runner receipt mismatch"):
                _verify_witness({**full, key: None}, *context)
        with self.assertRaises(FileExistsError):
            self.run_issue("another")
        self.assertEqual(result, read(self.out / "delivered-receipt.json"))

    def test_missing_and_wrong_reads(self):
        for key in self.reads:
            for reads in ({k: v for k, v in self.reads.items() if k != key},
                          {**self.reads, key: "0" * 64}):
                with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "delivered read"):
                    self.run_issue(reads=reads)
                self.assertFalse(self.out.exists())

    def test_session_must_be_new(self):
        for sid in (self.meta["prior_author_session_id"], "", None):
            with self.subTest(sid=sid), self.assertRaisesRegex(RuntimeError, "distinct nonempty"):
                self.run_issue(sid)
        self.assertFalse(self.out.exists())

    def test_modified_install(self):
        broken = self.base / "broken"
        (broken / "engines").mkdir(parents=True)
        for name in ("package.json", ".ubbot-version-manifest.json"):
            shutil.copyfile(self.payload / name, broken / name)
        (broken / "engines/recheck_component.py").write_bytes(b"# changed")
        with self.assertRaisesRegex(RuntimeError, "installed payload mismatch"):
            self.run_issue(payload=broken)
        self.assertFalse(self.out.exists())

    def test_concurrent_publish_is_exclusive(self):
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.run_issue, sid) for sid in ("first", "second")]
        winners = [j.result() for j in jobs if not j.exception()]
        self.assertEqual(len(winners), 1)
        self.assertEqual(sum(isinstance(j.exception(), FileExistsError) for j in jobs), 1)
        for name in ("component.json", "witness.json", "delivered-receipt.json"):
            self.assertEqual(read(self.out / name)["recheck_session_id"], winners[0]["recheck_session_id"])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -B check_witness.py <public TASK-P1-019 directory>")
    InstalledWitness.task = Path(sys.argv.pop()).resolve(strict=True)
    unittest.main(verbosity=2)
