# SPDX-License-Identifier: MulanPSL-2.0
"""Keep source object members, decoded locals and output examples separate."""
from copy import deepcopy
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
def module(label,name):
    s=importlib.util.spec_from_file_location(label,ROOT/name)
    value=importlib.util.module_from_spec(s)
    s.loader.exec_module(value)
    return value
limits=module('limits','skills/ub-workflow/scripts/preflight_w02.py')
text=module('notices','engines/verified/review_feedback.py')

class Binding(unittest.TestCase):
    def inspect(self,scope,display="Consumer observes a changed value."):
        values={'protocol_bit_layout':{'bit3':'fast'},'sample_register_inputs':[{'case':'blue','flags':'0x08'}]}
        packet=json.dumps(dict(environment_parameters=values))
        record=dict(file='engine.c',patch_id='B',trigger_condition=scope,
                    rationale="Bit 3 is set in the original.",impact=display)
        draft={'findings':[record]}
        base=deepcopy(draft);symbols=set()
        with patch.object(limits,'_read',return_value=packet):
            limits._review_scenarios(ROOT,[record],lambda p,c,m:symbols.add(c))
        with patch.object(text._PublicFiles,'read',return_value=packet):
            extra=text.inspect(ROOT,'W02',draft)
        self.assertEqual(base,draft)
        symbols.update(r['code']for r in extra)
        return symbols

    def test_local_not_a_register(self):
        for labels in ("dev->flags = 8. Local flags = 0.", "view.flags=0x08. Patched local flags = 2.",
                       "reply->inner.flags=8. 局部变量 flags=17。"):
            with self.subTest(labels=labels):
                codes=self.inspect('blue '+labels)
                self.assertFalse(codes & {'register_sample','profile_operand'},codes)
    def test_raw_input_must_still_match(self):
        for labels in ("dev->flags=2. Local flags=8.","dev->flags=8. raw flags=4.",
                       "dev->flags=8. dev->flags=0. local flags=8.",
                       "dev->flags=4 and peer->flags=8. local flags=0.",
                       "view.flags=128. New local flags=0x08.",
                       "local flags=8.", "inner_flags=8. Local flags=8."):
            with self.subTest(labels=labels):
                self.assertIn("register_sample",self.inspect('blue '+labels))
        for labels in ("dev->flags=2. Local flags=8.","dev->flags=4. local flags=0x80.",
                       "view.flags=128. New local flags=0x08."):
            self.assertIn("profile_operand",self.inspect('blue '+labels))
    def test_two_explicit_display_literals(self):
        for display in ('Actual "flags: 18MHz". Expected "flags: 2MHz".',
                        'Actual "flags: 18MHz"; expected "flags: 7MHz".',
                        'Previous output "flags: 2MHz". Revised output "flags: 18MHz".'):
            self.assertNotIn('register_display_scope',self.inspect('blue flags=8',display))
        for display in ('Printed "flags: 18MHz".','Expected "flags: 18MHz". Expected "flags: 2MHz".',
                        'Actual "flags: 18MHz". Older caller expects "other: 1MHz".',
                        'Actual "flags: 18MHz". No expected "flags: 7MHz".'):
            self.assertIn('register_display_scope',self.inspect('blue flags=8',display))
if __name__=='__main__':unittest.main()
