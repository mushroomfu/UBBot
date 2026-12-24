# SPDX-License-Identifier: MulanPSL-2.0
"""Search coverage and input integrity for bounded source windows."""
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest

module = runpy.run_path(str(Path(__file__).resolve().parents[1] / "evals/cannbot/source_view.py"))
locate = module["locate"]


class SearchCoverage(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.job = base / "task"
        self.job.mkdir()
        workspace = base / "workspace"
        path = "project/second/file.c"
        self.src = workspace / path
        self.src.parent.mkdir(parents=True)
        self.lines = [f"first use {i}" for i in range(12)] + ["second line", "third line"]
        raw = ("\n".join(self.lines) + "\n").encode()
        self.src.write_bytes(raw)
        (workspace / "index.json").write_text(json.dumps({path: hashlib.sha256(raw).hexdigest()}))
        (workspace / "local.json").write_text(json.dumps([path]))

    def test_page_is_a_permutation(self):
        req = dict(query="first|second|third", count=3)
        data = locate(self.job, req)
        self.assertEqual(data["total"], 14)
        self.assertEqual(set(row.split(" ", 2)[1] for row in data["rows"]), {"first", "second", "third"})
        out = data["rows"][:]
        while data["next_start"] is not None:
            data = locate(self.job, dict(req, start=data["next_start"]))
            out.extend(data["rows"])
        self.assertCountEqual(out, [f"second/file.c:{i} {s}" for i, s in enumerate(self.lines, 1)])
        self.assertEqual(out[:3], locate(self.job, dict(req, count=9))["rows"][:3])

    def test_path_does_not_count_as_a_literal_match(self):
        r = locate(self.job, dict(query="FIRST | second", count=2))
        self.assertTrue(any(row.endswith("second line") for row in r["rows"]))
        self.assertEqual(locate(self.job, dict(query="absent|never"))["total"], 0)
        self.assertEqual(locate(self.job, dict(query="first|none"))["rows"],
                         locate(self.job, dict(query="first"))["rows"])
        self.assertEqual(locate(self.job, dict(query="first|FIRST"))["total"], 12)

    def test_fail_closed(self):
        with self.assertRaises(ValueError):
            locate(self.job, dict(query="first|second", path="../outside"))
        with self.assertRaises(ValueError):
            locate(self.job, dict(query="|".join(str(i) for i in range(13))))
        self.src.write_bytes(b"first and second\n")
        with self.assertRaises(ValueError):
            locate(self.job, dict(query="first|second"))


if __name__ == "__main__":
    unittest.main()
