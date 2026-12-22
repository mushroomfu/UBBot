# SPDX-License-Identifier: MulanPSL-2.0
"""Field forwarding in the development workflow, independent of generated locks."""
import json
from pathlib import Path
import runpy
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
HELPER = "skills/ub-workflow/scripts/field_passthrough.py"
api = runpy.run_path(str(ROOT / HELPER))
assert_passthrough = api["assert_passthrough"]
check_field_subsets = api["check_field_subsets"]


class FieldPassthroughTests(unittest.TestCase):
    def test_exact_maps_allow_reordering_and_explicit_zero(self):
        assert_passthrough({"rate": 0, "burst": None}, {"burst": None, "rate": 0})
        assert_passthrough({}, {})

    def test_default_is_chosen_by_contract_only(self):
        defaults = {"rate": 8, "burst": 4}
        # In this example only absence defaults. Explicit empty stays empty.
        for request in ({}, {"options": {}}, {"options": {"rate": 0}}):
            with self.subTest(request=request):
                expected = request.get("options", defaults)
                assert_passthrough(expected, dict(expected))
                if "options" in request:
                    with self.assertRaisesRegex(AssertionError, "extra=.*burst"):
                        assert_passthrough(expected, {**defaults, **request["options"]})

    def test_missing_changed_and_extra_fields_are_diagnosed_without_values(self):
        with self.assertRaises(AssertionError) as failure:
            assert_passthrough({"mode": "private-value", "size": 0},
                               {"mode": "replacement", "extra_size": 0})
        self.assertEqual(str(failure.exception),
                         "field mismatch: missing=['size'], extra=['extra_size'], changed=['mode']")

    def test_invalid_observation_and_nested_type_drift_fail(self):
        for observed in (None, [], "", {1: 0}):
            with self.subTest(observed=observed), self.assertRaises(AssertionError):
                assert_passthrough({}, observed)
        for value in (False, 0.0, None, "0"):
            with self.subTest(value=value), self.assertRaisesRegex(AssertionError, "changed=.*items"):
                assert_passthrough({"items": [{"n": 0}]}, {"items": [{"n": value}]})

    def test_nonempty_field_shapes_have_no_duplicate_calls(self):
        for size in (1, 2, 3, 4):
            sample = dict.fromkeys("abcd"[:size], 0)
            seen = []

            def observe(fields):
                seen.append(frozenset(fields))
                return dict(fields)

            with self.subTest(size=size):
                check_field_subsets(sample, observe)
                full = frozenset(sample)
                shapes = {full} | {frozenset([k]) for k in full} | {full - {k} for k in full}
                self.assertCountEqual(seen, shapes - {frozenset()})
        with self.assertRaises(ValueError):
            check_field_subsets({}, dict)

    def test_full_sample_masks_default_merge_with_or_without_optional_argument(self):
        sample = {"limit": 0, "delay": 3, "enabled": False}
        for companion in (None, "present"):
            def observe(fields):
                base = {"delay": 1, "limit": 2, "enabled": companion is not None}
                return {**base, **fields}

            with self.subTest(companion=companion):
                assert_passthrough(sample, observe(sample))
                with self.assertRaisesRegex(AssertionError, "extra=.*delay"):
                    check_field_subsets(sample, observe)

    def test_pair_only_mutation_cannot_rewrite_the_expected_snapshot(self):
        sample = {"options": {"fast": False}, "size": 8, "delay": 1}

        def observe(fields):
            if fields.keys() == {"options", "delay"}:
                fields["options"]["fast"] = True
            return fields

        with self.assertRaisesRegex(AssertionError, "changed=.*options"):
            check_field_subsets(sample, observe)
        self.assertIs(sample["options"]["fast"], False)

    def test_installer_payload_contains_entry_and_linked_helper(self):
        manifest = "workflows/ub-workflow/manifest.yaml"
        workflow = yaml.safe_load((ROOT / manifest).read_text(encoding="utf-8"))
        entry = f"agents/{workflow['entry_agent']}.md"
        # Exercise the installer's actual file selection without creating a release.
        result = subprocess.check_output(
            ["node", "-e", "const {collectPayloadFiles} = require('./installer/bundle');"
             "console.log(JSON.stringify(collectPayloadFiles(process.cwd()).map(f => f.rel)))"],
            cwd=ROOT, encoding="utf-8",
        )
        payload = set(json.loads(result))
        self.assertIn(HELPER, payload)
        for path in (entry, "agents/ub-develop.md", "skills/ub-ut/SKILL.md"):
            with self.subTest(path=path):
                self.assertIn(path, payload)
                self.assertIn(HELPER, (ROOT / path).read_text(encoding="utf-8"))
