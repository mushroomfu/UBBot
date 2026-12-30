"""Check complete returned text and independently replay its pinned inputs."""
import hashlib
import json

if __package__:
    from ._files import doc, plain, records, relative
    from .meter import latest_inputs
else:
    from _files import doc, plain, records, relative
    from meter import latest_inputs


_ROLES = {
    "workflow/manifest.yaml": "workflows/code-review/manifest.yaml",
    "workflow/agent.md": "agents/code-reviewer.md",
    "workflow/SKILL.md": "skills/code-review/SKILL.md",
    "workflow/recheck.md": "skills/code-review/recheck/SKILL.md",
}


def hash_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def text_matches(payload, wire):
    """Match an entire envelope inside a single output, allowing lossless wrappers."""
    if not payload or not wire:
        return None
    if payload in wire:
        return "literal"
    if payload.replace("\n", "\r\n") in wire:
        return "crlf"
    for ascii_only in (False, True):
        escaped = json.dumps(payload, ensure_ascii=ascii_only)[1:-1]
        if escaped in wire:
            return "json-ascii" if ascii_only else "json"
        if json.dumps(escaped, ensure_ascii=ascii_only)[1:-1] in wire:
            return "nested-json"
    return None


def _label(value):
    if not isinstance(value, str) or not value.strip() or value.splitlines() != [value]:
        raise ValueError("expected a nonempty single-line label")
    return value


def _message(path, meta):
    raw = plain(path.with_suffix(".txt")).read_bytes()
    if hash_bytes(raw) != meta["digest"]:
        raise ValueError("tool response digest mismatch")
    marker = _label(meta["marker"])
    text = raw.decode("utf-8")
    lines = text.splitlines()
    if (not lines or lines[0] != "UBBot evidence " + marker
            or lines[-1] != "End evidence " + marker):
        raise ValueError("invalid envelope")
    return text


def delivered(folder, packet):
    """Return proofs for complete successful tool replies observed in this packet."""
    folder = plain(folder, directory=True)
    results = list(latest_inputs(packet))
    proof = []
    for path in records(folder / "tools"):
        meta = doc(path)
        if meta["success"] is not True:
            continue
        key = relative(path.stem, single=True)
        text = _message(path, meta)
        for call_id, output in results:
            if not isinstance(call_id, str) or not call_id.strip():
                continue
            mode = text_matches(text, output)
            if mode:
                proof.append(dict(tool=_label(meta["name"]), record=key, call_id=_label(call_id),
                                  reply_sha256=meta["digest"], complete=True, transport=mode))
                break
    return proof


def rendered_payload(path, data):
    text = data.decode("utf-8-sig").replace("\r\n", "\n")
    if path.startswith("fixture/") and not path.endswith((".json", ".patch")):
        return "\n".join(f"{i} | {line}" for i, line in enumerate(text.split("\n"), 1))
    return text


def _captured(folder):
    captured = {}
    for path in records(folder / "wire"):
        request = doc(path)
        if request["state"] != "settled":
            continue
        for row in request["delivered"]:
            if row["complete"] is not True:
                continue
            key = relative(row["record"], single=True)
            identity = (_label(row["tool"]), _label(row["call_id"]), row["reply_sha256"])
            if captured.setdefault(key, identity) != identity:
                raise ValueError("ambiguous proof")
    return captured


def replay_delivery(folder, task, payload):
    """Given trusted pins and observations, verify rendering and input coverage."""
    folder = plain(folder, directory=True)
    task = plain(task, directory=True)
    payload = plain(payload, directory=True)
    inputs = doc(folder / "inputs.json")
    for name in inputs:
        relative(name)
    covered = set()
    for key, (tool, _, digest) in _captured(folder).items():
        path = folder / "tools" / (key + ".json")
        meta = doc(path)
        if meta["success"] is not True or meta["name"] != tool or meta["digest"] != digest:
            raise ValueError("inconsistent tool message")
        text = _message(path, meta)
        if tool == "read_packet":
            blocks = []
            for name, sha in meta["files"].items():
                relative(name)
                if name not in inputs or inputs[name] != sha:
                    raise ValueError("unexpected source")
                src = payload / _ROLES[name] if name in _ROLES else task / name
                data = plain(src).read_bytes()
                if hash_bytes(data) != sha:
                    raise ValueError("source drift")
                blocks.append("=== " + name + " ===\n" + rendered_payload(name, data))
                covered.add(name)
            body = "\n\n".join(blocks)
        elif tool == "get_receipt":
            body = json.dumps(doc(folder / "delivered-receipt.json"), ensure_ascii=False, indent=2)
        else:
            continue
        marker = meta["marker"]
        if text != f"UBBot evidence {marker}\n{body}\nEnd evidence {marker}":
            raise ValueError("rendered payload altered")
    return bool(inputs) and covered == set(inputs)
