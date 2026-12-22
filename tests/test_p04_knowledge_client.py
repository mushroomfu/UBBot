# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P04 Knowledge Client (local snapshot, self-hosted MCP parity, version pin, fallback)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
PUBLIC_KB = UBBOT_ROOT.parent / "dist-public" / "UB-knowledge-public"
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.knowledge_client import KnowledgeClient


def _load_public_mcp(pub_root: Path):
    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("ubbot_test_public_mcp", pub_root / "public_mcp_server.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = prev_dont_write


class TestP04KnowledgeClient(unittest.TestCase):
    def test_local_and_self_hosted_mcp_parity_and_fallback(self) -> None:
        self.assertTrue((PUBLIC_KB / "public-release-manifest.json").is_file(), "Run UB-knowledge/scripts/export_public_snapshot.py first")

        # 1. Local offline snapshot query
        c_local = KnowledgeClient(local_snapshot_dir=PUBLIC_KB)
        r_local = c_local.query("ubus", module="UBUS")
        self.assertEqual(r_local["status"], "ok")
        self.assertEqual(r_local["mode"], "local_public_snapshot")
        self.assertGreater(len(r_local["cards"]), 0)

        # 2. Self-hosted MCP server query on ephemeral port returns identical cards & release_id
        public_mcp_server = _load_public_mcp(PUBLIC_KB)

        srv = public_mcp_server.start_server(PUBLIC_KB, host="127.0.0.1", port=0)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            c_mcp = KnowledgeClient(local_snapshot_dir=PUBLIC_KB, mcp_url=f"http://127.0.0.1:{port}/mcp")
            r_mcp = c_mcp.query("ubus", module="UBUS")
        finally:
            srv.shutdown()
            srv.server_close()

        self.assertEqual(r_mcp["status"], "ok")
        self.assertEqual(r_mcp["mode"], "self_hosted_mcp")
        self.assertEqual(r_mcp["release_id"], r_local["release_id"])
        self.assertEqual(r_mcp["cards"], r_local["cards"])

        # 3. Unreachable MCP falls back cleanly to local snapshot
        c_fb = KnowledgeClient(local_snapshot_dir=PUBLIC_KB, mcp_url="http://127.0.0.1:1/mcp", timeout_seconds=0.5)
        r_fb = c_fb.query("ubus", module="UBUS")
        self.assertEqual(r_fb["status"], "ok")
        self.assertTrue(r_fb["fallback_used"])
        self.assertEqual(r_fb["mode"], "local_public_snapshot")

        # 4. Version lock mismatch explicitly reported
        c_pin = KnowledgeClient(local_snapshot_dir=PUBLIC_KB, pinned_release_id="nonexistent-release-999")
        r_pin = c_pin.query("ubus", module="UBUS")
        self.assertEqual(r_pin["status"], "version_mismatch")

        # 5. Public snapshot must remain 100% free of bytecode caches even when unittest runs without -B
        self.assertEqual(list(PUBLIC_KB.rglob("__pycache__")), [])
        self.assertEqual(list(PUBLIC_KB.rglob("*.pyc")), [])

    def test_historical_finding_cards_default_off_across_local_and_mcp(self) -> None:
        self.assertTrue((PUBLIC_KB / "public-release-manifest.json").is_file())
        with tempfile.TemporaryDirectory(prefix="p04_hist_") as td:
            snap = Path(td) / "kb_pub"
            shutil.copytree(PUBLIC_KB, snap, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            token = "SYNTH_HISTORICAL_FINDING_TOKEN_98765"
            card_rel = "knowledge/modules/ubus/finding/synth-historical-case.md"
            card_path = snap / card_rel
            card_path.parent.mkdir(parents=True, exist_ok=True)
            card_text = (
                "---\n"
                "knowledge_id: ubus.finding.synth-historical-case\n"
                "card_type: finding\n"
                "status: reviewed\n"
                "historical: true\n"
                "modules:\n"
                "  - UBUS\n"
                "---\n\n"
                f"# Synthetic Historical Case\n\nContains {token}.\n"
            )
            card_path.write_text(card_text, encoding="utf-8", newline="\n")
            manifest_path = snap / "public-release-manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["cards"].append({
                "knowledge_id": "ubus.finding.synth-historical-case",
                "path": card_rel,
                "card_type": "finding",
                "status": "reviewed",
                "modules": ["UBUS"],
                "requires": [],
                "evidence_ids": ["ev-ubus-init"],
                "sha256": hashlib.sha256(card_path.read_bytes()).hexdigest(),
            })
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

            public_mcp_server = _load_public_mcp(snap)
            srv = public_mcp_server.start_server(snap, host="127.0.0.1", port=0)
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                c_local = KnowledgeClient(local_snapshot_dir=snap)
                c_mcp = KnowledgeClient(local_snapshot_dir=snap, mcp_url=f"http://127.0.0.1:{port}/mcp")

                # Default: historical finding excluded (0 hits)
                self.assertEqual(c_local.query(token, module="UBUS")["cards"], [])
                self.assertEqual(c_mcp.query(token, module="UBUS")["cards"], [])
                # String "false" must NOT coerce to True
                self.assertEqual(c_local.query(token, module="UBUS", include_findings="false")["cards"], [])  # type: ignore[arg-type]
                self.assertEqual(c_mcp.query(token, module="UBUS", include_findings="false")["cards"], [])  # type: ignore[arg-type]

                # Explicit include_findings=True returns exact 1 hit with parity
                r_loc_on = c_local.query(token, module="UBUS", include_findings=True)
                r_mcp_on = c_mcp.query(token, module="UBUS", include_findings=True)
                self.assertEqual(len(r_loc_on["cards"]), 1)
                self.assertTrue(r_loc_on["cards"][0]["is_historical_finding"])
                self.assertEqual(r_mcp_on["cards"], r_loc_on["cards"])
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
