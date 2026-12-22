# SPDX-License-Identifier: MulanPSL-2.0
"""Exercise publication guards with synthetic inputs only."""
import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engines import publication_labels
from scripts import audit_sources, verify_release_compliance


class PublicationTests(unittest.TestCase):
    def test_internal_label_matches_only_the_configured_prefix_and_value(self):
        marker = "[SampleOnly"
        labels = {"[": (len(marker), hashlib.sha256(marker.encode()).hexdigest())}
        with patch.object(publication_labels, "_LABELS", labels):
            self.assertFalse(publication_labels.has_internal_label("[Sample] [Public]"))
            self.assertTrue(publication_labels.has_internal_label("[Public] " + marker + "/module]"))
            self.assertEqual(
                verify_release_compliance._scan_text_bytes("test", marker.encode()),
                ["test: matched forbidden marker"],
            )

    def test_personal_home_directory_and_documentation_template(self):
        scan = verify_release_compliance._scan_text_bytes
        for prefix in (b"/" + b"Users/", b"C:" + b"\\Users\\"):
            self.assertTrue(scan("test", prefix + b"example-user/project"))
            self.assertFalse(scan("test", prefix + b"<account>/project"))

    def test_public_source_audit_retains_counts_without_private_paths(self):
        rev = "a" * 40
        outputs = [rev, "1", rev + "|2026-01-10|redact host metadata", "deploy/server.example"]
        with patch.object(audit_sources, "git_run", side_effect=outputs):
            result = audit_sources.audit_repo_history("UB-knowledge", rev)
        self.assertEqual(result["sensitive_or_scoped_path_count"], 1)
        self.assertEqual(result["redaction_related_commits"], [{"commit": rev[:12], "date": "2026-01-10"}])
        self.assertNotIn("deploy/server.example", json.dumps(result))

    def test_migration_log_excludes_personal_contact_fields(self):
        doc = json.loads((ROOT / "docs/migration/P07-kdebug-history-map.json").read_bytes())
        sources = doc["source_commits_inspected"]
        self.assertEqual(len(sources), 5)
        for source in sources:
            self.assertEqual(set(source), {"source_commit", "author_date", "subject"})
            self.assertRegex(source["source_commit"], r"^[0-9a-f]{40}$")
