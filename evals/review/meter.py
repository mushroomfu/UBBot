"""Offline arithmetic and public tool-output extraction. No request execution."""
import hashlib
import json
import stat

if __package__:
    from ._files import doc, plain, records
else:
    from _files import doc, plain, records


DISCOVERY_OUTPUT = 6144
_OUTPUT_TYPES = ("function_call_output", "custom_tool_call_output", "mcp_call_output")


def admission(*, maximum, remaining, inbound, requested, empty, recorded):
    """Compute the output allowance, including the one-time discovery cap."""
    opening = bool(empty and not recorded)
    cap = min(maximum, DISCOVERY_OUTPUT) if opening else maximum
    limit = min(cap, maximum if requested is None else requested, remaining - inbound)
    return max(0, limit), "tool_discovery" if opening else "ordinary"


def _tokens(count):
    if type(count) is not int or count < 0:
        raise ValueError("expected a nonnegative token count")
    return count


def used(q):
    """Keep the full reservation when the charge is unknown."""
    if q.get("state") == "rejected":
        return 0
    if "usage" in q:
        usage = q["usage"]
        return _tokens(usage["input_tokens"]) + _tokens(usage["output_tokens"])
    if q.get("state") == "upstream_rejected":
        return 0
    return _tokens(q["ceiling"])


def request_total(root):
    """Sum exactly one level of attempts under root, including interruptions."""
    total = 0
    for attempt in plain(root, directory=True).iterdir():
        if stat.S_ISREG(attempt.lstat().st_mode):
            plain(attempt)
            continue
        wire = plain(attempt, directory=True) / "wire"
        try:
            wire.lstat()
        except FileNotFoundError:
            continue
        total += sum(used(doc(path)) for path in records(wire))
    return total


def latest_inputs(obj):
    """Yield (call_id, text) only for tool outputs in the supplied input."""
    for item in obj.get("input", []):
        if not isinstance(item, dict) or item.get("type") not in _OUTPUT_TYPES:
            continue
        output = item.get("output")
        if isinstance(output, list):
            output = "\n".join(x.get("text", "") for x in output if isinstance(x, dict))
        if isinstance(output, str):
            yield item.get("call_id"), output


def context_parts(packet):
    """Fingerprint compact UTF-8 JSON blocks without retaining their contents."""
    def sign(value):
        raw = json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()
        return hashlib.sha256(raw).hexdigest(), len(raw)

    return {
        "input": [sign(x) for x in packet.get("input") or []],
        "tools": [sign(x) for x in packet.get("tools") or []],
        "instructions": sign(packet.get("instructions")),
        "schema": sign(packet.get("text")),
        "model": packet["model"],
    }


def extension_ceiling(full, previous, current):
    """Use only caller-confirmed settled input charges for the same session."""
    best, decision = full, {"basis": "whole_request"}
    for stamp, usage, old in previous:
        if not usage or usage < 1:
            continue
        if any(old[k] != current[k] for k in ("model", "instructions", "schema")):
            continue
        kept = additions = 0
        for kind in ("input", "tools"):
            prefix = True
            for index, (ident, nbytes) in enumerate(current[kind]):
                if prefix and index < len(old[kind]) and old[kind][index][0] == ident:
                    kept += nbytes
                else:
                    prefix = False
                    additions += nbytes + 96
        guard = usage + additions + 4096
        if guard < best:
            best = guard
            decision = dict(basis="confirmed_full_input_plus_new_bytes", source=stamp,
                            charged_input=usage, unchanged_bytes=kept,
                            new_bytes_including_framing=additions, framing=4096)
    return best, decision
