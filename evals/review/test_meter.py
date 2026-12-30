"""Synthetic inputs only."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from .meter import admission, context_parts, extension_ceiling, latest_inputs, request_total, used
else:
    from meter import admission, context_parts, extension_ceiling, latest_inputs, request_total, used


class MeterTests(unittest.TestCase):
    def test_discovery_is_once_even_after_a_refusal(self):
        def limit(empty=True, recorded=False, requested=None, left=30000, cap=23552):
            return admission(maximum=cap, remaining=left + 100, inbound=100,
                             requested=requested, empty=empty, recorded=recorded)

        self.assertEqual(limit(), (6144, "tool_discovery"))
        self.assertEqual(limit(cap=2000), (2000, "tool_discovery"))
        for value in (0, 100, 6144, 6500):
            self.assertEqual(limit(requested=value)[0], min(value, 6144))
        for flags in ((True, True), (False, False), (False, True)):
            self.assertEqual(limit(*flags), (23552, "ordinary"))
            self.assertEqual(limit(*flags, requested=8000), (8000, "ordinary"))
            self.assertEqual(limit(*flags, left=53), (53, "ordinary"))
            self.assertEqual(limit(*flags, left=-1), (0, "ordinary"))

    def test_state_and_usage_precedence(self):
        usage = dict(input_tokens=101, output_tokens=77, cached=88, reasoning=21)
        for state in ("pending", "unsettled", "wrong_model"):
            self.assertEqual(used(dict(state=state, ceiling=900)), 900)
        self.assertEqual(used(dict(state="upstream_rejected")), 0)
        self.assertEqual(used(dict(state="upstream_rejected", usage=usage)), 178)
        self.assertEqual(used(dict(state="rejected", usage=usage)), 0)
        for bad in (-1, True, 3.14):
            with self.assertRaises(ValueError):
                used(dict(state="unsettled", ceiling=bad))

    def test_cumulative_across_attempts_without_writes(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            root = Path(tmp)
            self.assertEqual(request_total(root), 0)
            rows = [dict(state="unsettled", ceiling=71680),
                    dict(state="settled", usage=dict(input_tokens=101, output_tokens=77, cached=88)),
                    dict(state="rejected", ceiling=9200)]
            for index, row in enumerate(rows):
                path = root / str(index % 2) / "wire" / f"{index}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(json.dumps(row).encode())
            (root / "other.json").write_bytes(b"ignored")
            before = {p: p.read_bytes() for p in root.rglob("*.json")}
            self.assertEqual(request_total(root), 71858)
            self.assertEqual(before, {p: p.read_bytes() for p in root.rglob("*.json")})

    def test_signatures_and_utf8_length(self):
        a = context_parts(dict(model="sample", input=[dict(b=2, a="字")]))
        b = context_parts(dict(model="sample", input=[dict(a="字", b=2)]))
        self.assertEqual(a, b)
        raw = '{"a":"字","b":2}'.encode()
        self.assertEqual(a["input"], [(hashlib.sha256(raw).hexdigest(), len(raw))])
        self.assertEqual(a["tools"], [])
        self.assertEqual(a["schema"], a["instructions"])
        self.assertNotIn("字", str(a))

    def test_prefix_stops_on_change_and_restarts_for_tools(self):
        old = context_parts(dict(model="sample", input=["a", "b", "c"], tools=[1]))
        new = context_parts(dict(model="sample", input=["a", "字", "c"], tools=[1, 2]))
        prior = [("large", 800, old), ("small", 100, old), ("zero", 0, old)]
        bound, decision = extension_ceiling(8000, prior, new)
        extra = 5 + 3 + 1 + 3 * 96
        self.assertEqual(bound, 100 + extra + 4096)
        self.assertEqual(decision, dict(basis="confirmed_full_input_plus_new_bytes",
                                       source="small", charged_input=100, unchanged_bytes=4,
                                       new_bytes_including_framing=extra, framing=4096))
        self.assertEqual(extension_ceiling(bound, prior, new), (bound, {"basis": "whole_request"}))

    def test_no_discount_for_different_context_or_unconfirmed_inputs(self):
        old = context_parts(dict(model="sample"))
        for change in ({"model": "other"}, {"instructions": "new"}, {"text": {}}):
            new = context_parts({"model": "sample", **change})
            self.assertEqual(extension_ceiling(9000, [("a", 9, old)], new),
                             (9000, {"basis": "whole_request"}))
        self.assertEqual(extension_ceiling(9000, [("a", None, old)], old)[0], 9000)

    def test_only_current_tool_outputs(self):
        rows = [None, dict(type="message", output="hidden"), dict(type="function_call_output", output=4)]
        for kind in ("function_call_output", "custom_tool_call_output", "mcp_call_output"):
            rows.append(dict(type=kind, call_id=kind, output=[{"text": "x"}, 3, {"text": "y"}]))
        self.assertEqual(list(latest_inputs({"input": rows})),
                         [(item["type"], "x\ny") for item in rows[-3:]])


if __name__ == "__main__":
    unittest.main()
