# SPDX-License-Identifier: MulanPSL-2.0
from types import SimpleNamespace
import unittest,hashlib,runpy,json
from pathlib import Path
api=runpy.run_path(str(Path(__file__).parents[1]/'evals/cannbot/native_catalog.py'))
class Gate(unittest.TestCase):
    def test_roles(self):
        for client in ['claude','opencode']:
            flow=SimpleNamespace(w='W01',client=client,enabled=True,sid='s')
            first=dict(session='s',role_stage_only=True,remaining_role_files=['manifest.yaml'])
            self.assertTrue(api['initial_native'](flow,first))
            self.assertTrue(api['needs_roles'](flow,first))
            for rec in [{},dict(session='other',remaining_role_files=[]),dict(first,remaining_role_files=[]),
                        dict(session='s',remaining_role_files=None),dict(session='s',remaining_role_files=[],receipt_only=True)]:
                self.assertTrue(api['needs_roles'](flow,rec))
            self.assertFalse(api['needs_roles'](flow,dict(session='s',remaining_role_files=[])))
            flow.enabled=False
            self.assertFalse(api['needs_roles'](flow,dict(session='s')))
            self.assertFalse(api['initial_native'](flow,first))
    def test_schema_only(self):
        blob=json.dumps({'model':'example','messages':[{'content':'should_never_appear'}],'tools':[
            {'type':'function','function':{'name':'read','parameters':{'description':'do_not_log','required':['path']}}}]}).encode()
        result=api['catalog'](blob)
        self.assertEqual(result['body'],hashlib.sha256(blob).hexdigest())
        self.assertEqual(result['entries'][0]['required'],['path'])
        self.assertNotIn('should_never_appear',str(result));self.assertNotIn('do_not_log',str(result))
        self.assertEqual(api['catalog'](b'{}')['entries'],[])
        self.assertNotEqual(api['catalog'](b'{"tools":[{"function":{"name":"bad name"}}]}')['state'],'checked')
        self.assertNotEqual(api['catalog'](b'not a request')['state'],'checked')
if __name__=='__main__':unittest.main()
