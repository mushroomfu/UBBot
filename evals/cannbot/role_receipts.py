# SPDX-License-Identifier: MulanPSL-2.0
"""Bind workflow reads to exact files, transport envelopes and a single session."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re

from receipt_reads import read_pairs
from packet_read import view_matches

NAMES = ("manifest.yaml", "agent.md")
MAX_VIEW = 8000


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _pieces(raw, limit):
    """Preserve every original byte and prefer boundaries between lines."""
    text = raw.decode("utf8")
    if not text or "\r" in text:
        raise ValueError("Expected nonempty UTF-8 text with LF endings.")
    start = 0
    while start < len(raw):
        stop = min(start + limit, len(raw))
        if stop < len(raw):
            line = raw.rfind(b"\n", start, stop)
            if line >= start:
                stop = line + 1
            else:
                while stop > start and raw[stop] & 0xc0 == 0x80:
                    stop -= 1
        if stop <= start:
            raise ValueError("Limit too short for a UTF-8 code point.")
        yield raw[start:stop]
        start = stop


class RoleFiles:
    """Take an in-memory snapshot of the installed role and manifest."""
    def __init__(self, client, home, entry, session, content):
        if not session or not re.fullmatch(r"[A-Za-z0-9_-]+", entry):
            raise ValueError("Expected a session and a local workflow name.")
        if set(content) != set(NAMES):
            raise ValueError("Expected the role and its manifest.")
        self.home = str(home).replace("\\", "/").rstrip("/")
        self.client = client
        self.session = session
        self.entry = entry
        self.parts = {}
        self.documents = {}
        self.aliases = {}
        for name in NAMES:
            raw = content[name]
            pieces = list(_pieces(raw, MAX_VIEW if client == "codex" else len(raw)))
            if not pieces or b"".join(pieces) != raw:
                raise ValueError("File split lost content.")
            members = []
            for i, part in enumerate(pieces, 1):
                p = Path(name)
                fname = name if len(pieces) == 1 else f"{p.stem}.part{i:03d}{p.suffix}"
                rel = "workflow/" + fname
                self.parts[rel] = part
                paths = [rel]
                if client == "opencode":
                    paths.append(f".opencode/workflows/{entry}/{rel}")
                for path in paths:
                    self.aliases[path] = rel
                    self.aliases[self.home + "/" + path] = rel
                members.append(rel)
            self.documents[name] = dict(sha256=_digest(raw), size=len(raw), paths=members)

    def install(self):
        home = Path(self.home).resolve(strict=True)
        for name in NAMES:
            source = home / "workflow" / name
            if (source.is_symlink() or not source.resolve().is_relative_to(home)
                    or _digest(source.read_bytes()) != self.documents[name]["sha256"]):
                raise ValueError("Unexpected workflow source.")
        for rel, raw in self.parts.items():
            target = home / rel
            if target.name in NAMES:
                continue
            if not target.resolve().is_relative_to(home / "workflow") or target.is_symlink():
                raise ValueError("Invalid workflow member.")
            with target.open("xb") as stream:
                stream.write(raw)
        return list(self.parts)

    def index(self):
        return dict(session=self.session, documents=self.documents,
                    hashes={name: _digest(raw) for name, raw in self.parts.items()})

    def _accepted(self, w):
        return (w.get("session") == self.session and w.get("status") == 200
                and not w.get("error") and w.get("controller_request")
                and w.get("message_ids") and w.get("start") and w.get("end")
                and w["end"] >= w["start"]
                and re.fullmatch("[0-9a-f]{64}", w.get("raw_gateway_response_sha256") or ""))

    def verify(self, history, pending=None):
        """Pending evidence can guide the next read but never certify it."""
        previous = []
        good = {}
        wires = list(history)
        if pending is not None:
            wires.append(pending)
        for wire in wires:
            if wire.get("session") != self.session:
                continue
            if wire is not pending and not self._accepted(wire):
                continue
            for token, path, body in read_pairs(self.client, wire.get("tools", [])):
                rel = self.aliases.get(path)
                if rel is None or rel in good:
                    continue
                producers = [q for q in previous if token in q.get("calls", [])]
                if len(producers) != 1 or producers[0]["end"] > wire.get("start", ""):
                    continue
                producer = producers[0]
                if producer["calls"].count(token) != 1:
                    continue
                if not wire.get("controller_request") or producer["controller_request"] == wire["controller_request"]:
                    continue
                relative = path.removeprefix(self.home + "/")
                raw = self.parts[rel]
                if not view_matches(self.client, raw.decode("utf8"), self.home, body, relative):
                    continue
                good[rel] = dict(tool_call=token, path=path, sha256=_digest(raw),
                                 origin=producer["controller_request"], receiver=wire["controller_request"])
            if wire is not pending:
                previous.append(wire)
        receipts = {}
        if pending is None:
            for name, item in self.documents.items():
                if all(path in good for path in item["paths"]):
                    parts = [good[x] for x in item["paths"]]
                    if len({p["tool_call"] for p in parts}) != len(parts):
                        continue
                    receipts[name] = dict(verified=True, session=self.session, file=name,
                                          sha256=item["sha256"], size=item["size"], parts=parts)
        return receipts, [p for p in self.parts if p not in good]
