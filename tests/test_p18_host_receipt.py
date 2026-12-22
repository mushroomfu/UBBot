# SPDX-License-Identifier: MulanPSL-2.0
"""W01 host output, invocation and tree identity must agree in direct consumers."""
from __future__ import annotations

import copy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines.compile_runner import W01_COMPILE_CHECK_SCRIPT, run_compile_verification
from engines.delivery_preview import compute_series_digest, validate_compile_receipt
from engines.recheck_component import compute_patch_digest


class HostReceiptTests(unittest.TestCase):
    def test_receipt_matches_actual_subprocess_and_patch(self):
        with tempfile.TemporaryDirectory(prefix="host check ") as folder:
            repo = Path(folder)

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo, text=True, encoding="utf-8").strip()

            git("init", "-q")
            git("config", "core.autocrlf", "false")
            git("config", "user.name", "QA")
            git("config", "user.email", "qa@example.org")
            path = repo / "main.c"
            path.write_bytes(b"int main(void) { return 0; }\n")
            git("add", "main.c")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            receipts = []
            for n in (1, 2):
                path.write_bytes(f"int main(void) {{ return {n}; }}\n".encode())
                git("commit", "-qam", f"change {n}")
                tree = git("rev-parse", "HEAD^{tree}")
                diff = git("diff", base, "HEAD") + "\n"
                result = run_compile_verification(
                    mode="module", target_dir=repo,
                    command=[sys.executable, "-B", "-c", W01_COMPILE_CHECK_SCRIPT, tree, str(ROOT)])
                self.assertEqual(result["status"], "passed", result)
                receipt = result["receipt"]
                self.assertEqual(receipt["host_check"], {"tree": tree, "files": 1})
                self.assertIs(receipt["target_toolchain_executed"], False)
                receipt.update(target_tree=tree, base_commit=base, patch_digest=compute_patch_digest(diff),
                               series_digest=compute_series_digest(base, [diff]))
                receipts.append(receipt)

            first, second = receipts

            def check(record):
                return validate_compile_receipt(
                    record, expected_base_commit=base, expected_target_tree=first["target_tree"],
                    actual_series_digest=first["series_digest"], expected_single_patch_digest=first["patch_digest"])

            ok, errors, _ = check(first)
            self.assertTrue(ok, errors)
            for keys in (("stdout_tail",), ("host_check",), ("command",), ("command_argv",),
                         ("command", "stdout_tail", "env_summary"), ("command", "command_argv", "stdout_tail", "host_check")):
                with self.subTest(keys=keys):
                    mixed = {**first, **{k: second[k] for k in keys}}
                    self.assertFalse(check(mixed)[0])
            legacy = copy.deepcopy(first)
            legacy.pop("host_check")
            legacy.pop("command_argv")
            legacy["command"] = legacy["command"].replace(sys.executable, "C:/Program Files/Python/python.exe", 1)
            self.assertTrue(check(legacy)[0])
            self.assertFalse(check(dict(legacy, command=second["command"]))[0])
            self.assertFalse(check(dict(legacy, stdout_tail=second["stdout_tail"]))[0])
            self.assertFalse(check(dict(legacy, stdout_tail=""))[0])
            self.assertFalse(check(dict(first, target_toolchain_executed=True))[0])
