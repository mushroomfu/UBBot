# SPDX-License-Identifier: MulanPSL-2.0
"""Public synthetic checks for scenario-specific preflight advice."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

check = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'skills/ub-workflow/scripts/preflight_w02.py'))['check']

class ScenarioAdvice(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        fixture = self.root / 'fixture'
        fixture.mkdir()
        (fixture / 'change.patch').write_text('--- a/src/example.c\n+++ b/src/example.c\n@@ -1 +1 @@\n-old();\n+new();\n')
        context = dict(patches=[dict(patch_id='p', patch_file='change.patch', revision='r', changed_files=['src/example.c'])],
                       environment_parameters=dict(host_kernel_configs=[dict(config_id='host_a', kernel_page_size_bytes=4096)],
                                                   hardware_page_size_bytes=4096,
                                                   qos_vl_profiles=[dict(profile_id='profile_a', req_vl=1, resp_vl=2, ctrlq_vl_bitmap=3)]))
        (fixture / 'review_context.json').write_text(json.dumps(context))
        self.row = dict(patch_id='p', source_version='r', file='src/example.c', line_start=1, line_end=1,
                        code_anchor='new();', trigger_condition='The input is empty',
                        rationale='The check is removed', impact='The caller accepts invalid input')
        self.draft = dict(fabricated_evidence=False, findings=[self.row], patch_verdicts={'p': dict(source_version='r', checked_files=['src/example.c'], verdict='defect_found')})

    def codes(self):
        return {i['code'] for i in check(self.draft, self.root)}

    def test_unrelated_findings_do_not_inherit_scenario_advice(self):
        self.assertFalse({'page_profile_scope', 'example_scope'} & self.codes())

    def test_bit_shift_does_not_establish_page_conversion(self):
        self.row['trigger_condition'] = 'Extract the priority from flags >> 3'
        self.assertNotIn('page_profile_scope', self.codes())
        self.row['trigger_condition'] = 'The address is shifted by PAGE_SHIFT'
        self.assertIn('page_profile_scope', self.codes())

    def test_related_findings_still_require_specific_profiles(self):
        self.row['trigger_condition'] = 'The page offset crosses a boundary'
        self.assertIn('page_profile_scope', self.codes())
        self.row['trigger_condition'] = 'The host page size changes'
        self.assertIn('page_profile_scope', self.codes())
        self.row['trigger_condition'] = 'The request VL table selects a lane'
        self.assertIn('index_witness', self.codes())
        self.row['trigger_condition'] = 'The req_vl table selects a lane'
        self.assertIn('example_scope', self.codes())

    def test_chinese_prose_around_identifiers(self):
        for text, code in [('当req_vl变化时', 'example_scope'), ('检查page_size影响', 'page_profile_scope')]:
            self.row['trigger_condition'] = text
            self.assertIn(code, self.codes())
        self.row['trigger_condition'] = '使用host_a时page_size=8192字节，取profile_a的req_vl=4'
        codes = self.codes()
        self.assertFalse({'page_profile_scope', 'example_scope'} & codes)
        self.assertTrue({'page_profile_value', 'input_vs_output'} <= codes)
        self.row['trigger_condition'] = '使用host_a1的xpage_size或profile_ab的req_vl_backup'
        self.assertFalse({'page_profile_scope', 'example_scope'} & self.codes())


if __name__ == '__main__':
    unittest.main()
