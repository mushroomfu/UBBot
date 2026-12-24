# SPDX-License-Identifier: MulanPSL-2.0
"""Read receipt tests with synthetic UTF-8 documents and protocol records."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "evals/cannbot"
sys.path.insert(0, str(TOOLS))
try:
    from role_receipts import MAX_VIEW, RoleFiles
finally:
    sys.path.pop(0)


class FileReceipts(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.home = Path(self.root.name)
        self.files = {"agent.md": ("试验\n" * 2400 + "🙂" * 2550 + "end").encode(),
                      "manifest.yaml": b"entry: driver\n"}
        (self.home / "workflow").mkdir()
        for name, raw in self.files.items():
            (self.home / "workflow" / name).write_bytes(raw)
        self.reader = RoleFiles("codex", self.home, "trial", "local", self.files)
        self.paths = self.reader.install()

    def history(self):
        def wire(i):
            return dict(session="local", status=200, start=str(i*2), end=str(i*2+1), calls=[],
                        controller_request="req"+str(i), message_ids=["id"+str(i)],
                        tools=[], raw_gateway_response_sha256="b"*64)
        old, new = wire(1), wire(2)
        for i, (name, content) in enumerate(self.reader.parts.items()):
            token = "read"+str(i)
            old["calls"].append(token)
            new["tools"].append(dict(type="function_call", call_id=token, namespace="mcp__workspace",
                                     name="read_file", arguments=json.dumps(dict(path=name))))
            new["tools"].append(dict(type="function_call_output", call_id=token,
                                     output=[dict(type="input_text", text="Wall time: 0.1 seconds\nOutput:"),
                                             dict(type="input_text", text=content.decode())]))
        return old, new

    def test_lossless(self):
        for name, info in self.reader.documents.items():
            parts = [(self.home / k).read_bytes() for k in info["paths"]]
            self.assertTrue(all(0 < len(t) <= MAX_VIEW and t.decode() for t in parts))
            self.assertEqual(b"".join(parts), self.files[name])
            self.assertEqual(info["sha256"], hashlib.sha256(self.files[name]).hexdigest())
        self.assertGreater(len(self.paths), 3)
        old, new = self.history()
        docs, missing = self.reader.verify([old, new])
        self.assertEqual(set(docs), set(self.files))
        self.assertFalse(missing)
        self.assertEqual(self.reader.verify([old], pending=new), ({}, []))

    def test_no_inference_from_first_or_last_block(self):
        old, new = self.history()
        for slice_ in (slice(2, 4), slice(4, 6), slice(-2, None)):
            broken = copy.deepcopy(new)
            del broken["tools"][slice_]
            got, missing = self.reader.verify([old, broken])
            self.assertEqual(list(got), ["manifest.yaml"])
            self.assertEqual(len(missing), 1)
        trimmed = copy.deepcopy(new)
        trimmed["tools"][3]["output"][1]["text"] = "试验\n…truncated…\nend"
        self.assertNotIn("agent.md", self.reader.verify([old, trimmed])[0])

    def test_origin_path_and_order(self):
        old, new = self.history()
        for source in [dict(old, session="other"), dict(old, status=400), dict(old, raw_gateway_response_sha256=""),
                       dict(old, end="8"), dict(old, calls=old["calls"] * 2), dict(old, message_ids=[])]:
            self.assertEqual(self.reader.verify([source, new])[0], {})
        for target in [dict(new, session="other"), dict(new, status=400), dict(new, error="bad"),
                       dict(new, tools=new["tools"]*2), dict(new, tools=list(reversed(new["tools"])))]:
            self.assertEqual(self.reader.verify([old, target])[0], {})
        for wrong in ["../"+self.paths[1], "/elsewhere/"+self.paths[1], "workflow/agent.md"]:
            corrupted = copy.deepcopy(new)
            corrupted["tools"][2]["arguments"] = json.dumps(dict(path=wrong))
            self.assertNotIn("agent.md", self.reader.verify([old, corrupted])[0])
        self.assertEqual(self.reader.verify([new, old])[0], {})

    def test_change_after_snapshot(self):
        (self.home / "workflow/agent.md").write_bytes(b"substitute")
        with self.assertRaises(ValueError):
            self.reader.install()

    def test_small_files_and_other_clients(self):
        for client in ("dsh", "opencode", "claude", "kimi", "zcode", "agy"):
            layout = RoleFiles(client, self.home, "trial", "local", self.files)
            self.assertEqual(set(layout.parts), {"workflow/agent.md", "workflow/manifest.yaml"})
            self.assertEqual(layout.parts["workflow/agent.md"], self.files["agent.md"])
        with self.assertRaises(ValueError):
            RoleFiles("codex", self.home, "../trial", "local", self.files)


if __name__ == "__main__":
    unittest.main()
