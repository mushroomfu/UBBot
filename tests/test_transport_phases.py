# SPDX-License-Identifier: MulanPSL-2.0
"""Public tests for full packet reads, bounded review loops and source windows."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "evals/cannbot"
sys.path.insert(0, str(TOOLS))
try:
    import packet_read
    import review_state
    import source_focus
    import window_budget
finally:
    sys.path.pop(0)


class TransportPhases(unittest.TestCase):
    def test_cannot_confuse_directory_listing_and_full_view(self):
        self.assertFalse(packet_read.view_matches("zcode", "data\n", "root", "1\tpacket.txt\n2\t"))
        self.assertTrue(packet_read.view_matches("zcode", "data\n", "root", "1\tdata\n2\t"))
        self.assertFalse(packet_read.view_matches("zcode", "data\nmore\n", "root", "1\tdata\n2\t"))
        self.assertFalse(packet_read.view_matches("zcode", "data\nmore\n", "root", "1\tmore\n2\tdata\n3\t"))

    def test_readback_only_for_unresolved_errors(self):
        for workflow, issue, scope in (("W03", "witness", "session_receipt.json"),
                                       ("W04", "hash_mismatch", "observation_digests.json"),
                                       ("W02", "anchor_range", "public_contract")):
            audit = dict(ready=False, issues=[{"level": "error", "code": issue}])
            check = review_state.retry_scope
            self.assertEqual(check(workflow, audit, 1, [], 120000, 10000), scope)
            self.assertFalse(check(workflow, audit, 1, [], 35000, 10000))
            self.assertFalse(check(workflow, audit, 2, [], 120000, 10000))
            self.assertFalse(check(workflow, dict(audit, ready=True), 1, [], 120000, 10000))

    def test_context_reserves_output(self):
        def check(**opts):
            state = dict(balance=145000, last_input=19800, turns=6, reads=8,
                         role_pending=False, written=False)
            return window_budget.finish_reading(**dict(state, **opts))
        self.assertTrue(check())
        self.assertFalse(check(balance=340000))
        self.assertFalse(check(written=True))
        self.assertFalse(check(role_pending=True))
        self.assertFalse(check(reads=0))
        self.assertFalse(check(last_input=0))
        with self.assertRaises(ValueError):
            check(balance=-1)

    def test_source_search_returns_original_file_lines(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            src = folder / "project/unit.c"
            src.parent.mkdir()
            original = b"int unit_report(void)\n{\n\treturn 1;\n}\n"
            src.write_bytes(original)
            evidence = source_focus.source_excerpt(
                folder, "**unit report**", {"requirement": "unit report"}, "unit")
            self.assertIn("FILE unit.c", evidence)
            self.assertIn("3 \treturn 1;", evidence)
            self.assertEqual(hashlib.sha256(src.read_bytes()).digest(), hashlib.sha256(original).digest())


if __name__ == "__main__":
    unittest.main()
