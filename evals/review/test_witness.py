"""Pure checks of the original adapter using tiny, generated in-memory inputs."""
import hashlib
import unittest

if __package__:
    from . import witness
    from .adapter import HERE, WITNESS_SHA256
else:
    import witness
    from adapter import HERE, WITNESS_SHA256


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class WitnessTests(unittest.TestCase):
    def test_original_bytes(self):
        self.assertEqual(sha((HERE / "witness.py").read_bytes()), WITNESS_SHA256)

    def test_two_tree_binding_and_diff(self):
        data = {"fixture/revisions/v1/f": b"before\r\n", "fixture/revisions/v2/f": b"after\n"}
        v1, v2 = sha(b"f\0before\r\n\0"), sha(b"f\0after\n\0")
        meta = dict(prior_verdict_version="v1-" + v1[:8], current_target_version="v2-" + v2)
        diff, trees, files = witness._revisions(data, meta)
        self.assertEqual(trees, {"v1": v1, "v2": v2})
        self.assertEqual(files, {"f": sha(b"after\n")})
        self.assertEqual(diff, "--- a/f\n+++ b/f\n@@ -1 +1 @@\n-before\n+after\n")
        data["fixture/revisions/v1/f"] = b"before\n"
        with self.assertRaisesRegex(ValueError, "version does not match"):
            witness._revisions(data, meta)

    def test_reject_unpaired_and_empty_diff(self):
        for name in ("other", "f"):
            data = {"fixture/revisions/v1/f": b"x", "fixture/revisions/v2/" + name: b"x"}
            meta = dict(prior_verdict_version="v1-" + sha(b"f\0x\0"),
                        current_target_version="v2-" + sha(name.encode() + b"\0x\0"))
            with self.assertRaisesRegex(ValueError, "paired revision|empty revision"):
                witness._revisions(data, meta)

    def test_reject_duplicate_or_missing_fields(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            witness._unique([("x", 1), ("x", 1)])
        with self.assertRaisesRegex(RuntimeError, "runner receipt mismatch"):
            witness._verify_witness({}, "sample", "challenge", "new", "old", "v2", "tree", {})


if __name__ == "__main__":
    unittest.main()
