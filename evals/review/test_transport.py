"""Synthetic envelopes and immutable source pins for the public replay contract."""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from .transport import delivered, hash_bytes, rendered_payload, replay_delivery, text_matches
    from .meter import request_total
else:
    from transport import delivered, hash_bytes, rendered_payload, replay_delivery, text_matches
    from meter import request_total


def write(path, value):
    path.write_bytes(json.dumps(value, ensure_ascii=False).encode())


def packet(text, call_id="sample"):
    return dict(input=[dict(type="function_call_output", call_id=call_id, output=text)])


class TransportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "attempt"
        self.tools = self.folder / "tools"
        self.wire = self.folder / "wire"
        self.task = self.root / "task"
        self.payload = self.root / "product"
        for path in (self.tools, self.wire, self.task / "fixture", self.payload / "agents"):
            path.mkdir(parents=True)
        src = b"\xef\xbb\xbfhello\r\nlast\r\n"
        role = 'read "示例"'.encode()
        self.source = self.task / "fixture/file.c"
        self.source.write_bytes(src)
        (self.payload / "agents/code-reviewer.md").write_bytes(role)
        self.pins = {"fixture/file.c": hash_bytes(src), "workflow/agent.md": hash_bytes(role)}
        write(self.folder / "inputs.json", self.pins)
        self.body = ('=== fixture/file.c ===\n1 | hello\n2 | last\n3 | \n\n'
                     '=== workflow/agent.md ===\nread "示例"')
        self.text = self.message("read", "read_packet", self.body, files=self.pins)
        self.proof = delivered(self.folder, packet(self.text))
        self.settle(self.proof)

    def message(self, key, name, body, **extra):
        marker = "nonce-" + key
        text = f"UBBot evidence {marker}\n{body}\nEnd evidence {marker}"
        (self.tools / (key + ".txt")).write_bytes(text.encode())
        write(self.tools / (key + ".json"), dict(success=True, marker=marker, name=name,
                                                  digest=hash_bytes(text.encode()), **extra))
        return text

    def settle(self, rows, state="settled"):
        write(self.wire / "a.json", dict(state=state, delivered=rows))

    def replay(self):
        return replay_delivery(self.folder, self.task, self.payload)

    def test_round_trip_and_receipt(self):
        self.assertEqual(self.proof, [dict(tool="read_packet", record="read", call_id="sample",
                                          reply_sha256=hash_bytes(self.text.encode()),
                                          complete=True, transport="literal")])
        self.assertTrue(self.replay())
        receipt = {"field": "示例"}
        write(self.folder / "delivered-receipt.json", receipt)
        text = self.message("proof", "get_receipt", json.dumps(receipt, ensure_ascii=False, indent=2))
        proof = delivered(self.folder, packet(text, "second"))
        self.assertEqual(len(proof), 1)
        self.settle(self.proof + proof)
        self.assertTrue(self.replay())
        write(self.folder / "delivered-receipt.json", {"field": "different"})
        with self.assertRaisesRegex(ValueError, "rendered payload"):
            self.replay()

    def test_rendering_exceptions(self):
        for name in ("fixture/a.patch", "fixture/a.json", "other.txt"):
            self.assertEqual(rendered_payload(name, b"\xef\xbb\xbftext\r\n"), "text\n")

    def test_lossless_wrappers(self):
        value = 'tag ["资料"]\n\tcontrol\\name\nEND'
        for encoded, mode in ((value, "literal"), (value.replace("\n", "\r\n"), "crlf"),
                              (json.dumps(value), "json-ascii"),
                              (json.dumps(value, ensure_ascii=False), "json"),
                              (json.dumps(json.dumps(value)), "nested-json")):
            self.assertEqual(text_matches(value, encoded), mode)
        for encoded in (self.text.replace("\n", "\r\n"), json.dumps(self.text),
                        json.dumps(json.dumps(self.text))):
            self.assertEqual(len(delivered(self.folder, packet(encoded))), 1)
        output = self.text.split("\n")
        self.assertEqual(delivered(self.folder, packet([{"text": x} for x in output])), self.proof)

    def test_no_marker_only_truncation_or_cross_call_splice(self):
        for text in ("nonce-read", "", self.text[:-1], self.text[1:], self.text.replace("hello", ""),
                     self.text.replace("示例", "changed"), self.text.replace(" | ", "|")):
            self.assertEqual(delivered(self.folder, packet(text)), [])
        for missing in (None, "", " "):
            self.assertEqual(delivered(self.folder, packet(self.text, missing)), [])
        split = packet(self.text[:50])["input"] + packet(self.text[50:], "other")["input"]
        self.assertEqual(delivered(self.folder, dict(input=split)), [])

    def test_bad_digest_envelope_and_unsuccessful_record(self):
        path = self.tools / "read.json"
        meta = json.loads(path.read_bytes())
        write(path, {**meta, "success": False})
        self.assertEqual(delivered(self.folder, packet(self.text)), [])
        with self.assertRaises(ValueError):
            self.replay()
        for change in ({"digest": "0" * 64}, {"marker": "different"}):
            write(path, {**meta, **change})
            with self.assertRaises(ValueError):
                delivered(self.folder, packet(self.text))

    def test_only_complete_settled_full_coverage(self):
        self.settle(self.proof, "pending")
        self.assertFalse(self.replay())
        self.settle([{**self.proof[0], "complete": False}])
        self.assertFalse(self.replay())
        self.settle(self.proof)
        write(self.folder / "inputs.json", {**self.pins, "extra": "0" * 64})
        self.assertFalse(self.replay())
        self.settle([])
        write(self.folder / "inputs.json", {})
        self.assertFalse(self.replay())

    def test_conflicting_observations_and_metadata(self):
        self.settle(self.proof * 2)
        self.assertTrue(self.replay())
        for change in ({"call_id": "other"}, {"reply_sha256": "0" * 64}, {"tool": "other"}):
            altered = {**self.proof[0], **change}
            self.settle(self.proof + [altered])
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                self.replay()
        for key in ("tool", "reply_sha256", "call_id"):
            self.settle([{**self.proof[0], key: "" if key == "call_id" else "bad"}])
            with self.assertRaises(ValueError):
                self.replay()

    def test_pins_rendering_and_raw_bytes_are_independent(self):
        write(self.folder / "inputs.json", {**self.pins, "fixture/file.c": "0" * 64})
        with self.assertRaisesRegex(ValueError, "unexpected source"):
            self.replay()
        write(self.folder / "inputs.json", self.pins)
        altered = self.message("read", "read_packet", self.body.upper(), files=self.pins)
        self.settle(delivered(self.folder, packet(altered)))
        with self.assertRaisesRegex(ValueError, "rendered payload"):
            self.replay()
        self.source.write_bytes(b"hello\nlast\n")
        with self.assertRaisesRegex(ValueError, "source drift"):
            self.replay()

    def test_duplicate_keys(self):
        (self.folder / "inputs.json").write_bytes(b'{"x":1,"x":2}')
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.replay()

    def test_reject_untrusted_names_before_open(self):
        for unsafe in ("../x", "a/../x", "/abs", "C:/abs", "C:rel", r"..\x", r"\\host\share",
                       "x:stream", "dir//file", "./x", "NUL.txt", ".. /x", "x.", ""):
            with self.subTest(path=unsafe):
                write(self.folder / "inputs.json", {unsafe: "0" * 64})
                with self.assertRaises(ValueError):
                    self.replay()
                write(self.folder / "inputs.json", self.pins)
                self.settle([{**self.proof[0], "record": unsafe}])
                with self.assertRaises(ValueError):
                    self.replay()
                self.settle(self.proof)
        self.settle([{**self.proof[0], "record": "sub/key"}])
        with self.assertRaises(ValueError):
            self.replay()

    def test_link_and_reparse_attributes_never_followed(self):
        original = Path.lstat

        def annotated(path):
            info = original(path)
            if path == target:
                return type("Link", (), dict(st_mode=mode, st_file_attributes=flags))
            return info

        for target, mode, flags in (
                (self.payload / "agents", stat.S_IFDIR, stat.FILE_ATTRIBUTE_REPARSE_POINT),
                (self.source, stat.S_IFLNK, 0),
                (self.tools / "read.txt", stat.S_IFLNK, 0),
                (self.wire / "a.json", stat.S_IFLNK, 0)):
            with self.subTest(target=target), patch.object(Path, "lstat", annotated):
                with self.assertRaises(ValueError):
                    self.replay()

    def test_real_links_in_source_and_records(self):
        def link_dir(link, target):
            try:
                link.symlink_to(target, target_is_directory=True)
            except OSError as exc:
                if os.name != "nt" or exc.winerror != 1314:
                    raise
                # CPython on Windows can create directory junctions without
                # the separate privilege required for symbolic links.
                try:
                    import _winapi
                    _winapi.CreateJunction(str(target), str(link))
                except (ImportError, AttributeError, PermissionError):
                    self.skipTest("host denies both symbolic links and junctions")

        link = self.root / "alias"
        link_dir(link, self.folder)
        with self.assertRaises(ValueError):
            delivered(link, packet(self.text))
        with self.assertRaises(ValueError):
            request_total(self.root)
        fixture = self.source.parent
        actual = fixture.rename(self.task / "actual")
        link_dir(fixture, actual)
        with self.assertRaises(ValueError):
            self.replay()
        actual = self.tools.rename(self.folder / "real-tools")
        link_dir(self.tools, actual)
        with self.assertRaises(ValueError):
            delivered(self.folder, packet(self.text))


if __name__ == "__main__":
    unittest.main()
