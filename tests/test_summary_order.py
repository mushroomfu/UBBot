# SPDX-License-Identifier: MulanPSL-2.0
"""Public examples of counts that do not uniquely determine arrival order."""
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch
import json
import hashlib
import unittest
import importlib.util

P=Path(__file__).resolve().parents[1]/"engines/verified/review_feedback.py"
spec=importlib.util.spec_from_file_location("review_claims",P)
feedback=importlib.util.module_from_spec(spec)
spec.loader.exec_module(feedback)
COUNTS={"cases":[{"events_sent":7,"input_summary":{"open":4,"close":3,"evicted_oldest":"OPEN"}},
                 {"events_sent":6,"input_summary":{"open":3,"close":3}}]}

class Order(unittest.TestCase):
    def alerts(self,reason,data=COUNTS,path="data.json",wrong=False):
        raw=json.dumps(data)
        sig=hashlib.sha256(raw.encode()).hexdigest()
        record={"session_receipt":{"read_v2_files_sha256":{path:"0"*64 if wrong else sig}},
                "claim_verdicts":{"x":{"rationale":reason,"evidence_location":"revisions/v2/data.json:1-1"}}}
        before=deepcopy(record)
        requests=[]
        def read(_,p):
            requests.append(p)
            if p=="fixture/revisions/v2/data.json":
                return raw
        with patch.object(feedback._PublicFiles,'read',read):
            notes=feedback.inspect(P.parent,"W03",record)
        self.assertEqual(record,before)
        self.assertFalse(any(".." in p or p.startswith("/") for p in requests))
        for item in notes:
            if item['code']=='aggregate_order':
                self.assertNotRegex(item['message'],r"OPEN|CLOSE|data\.json|[0-9]+")
        return {n['code']for n in notes}
    def test_asserted(self):
        for text in ("v2 trace: event 7 adds OPEN and evicts OPEN.",
                     "The table records that the 7th event was CLOSE.",
                     "v2 记录显示第7次输入为 OPEN。"):
            self.assertIn("aggregate_order",self.alerts(text),text)
    def test_conditional(self):
        for text in ("v2 trace: event 7 evicts OPEN.",
                     "In the trace it is unknown whether event 7 adds OPEN.",
                     "If these records share a prefix, event 7 adds OPEN.",
                     "v1 trace: event 7 adds OPEN. v2 trace: no order is shown.",
                     "The v2 trace records 7 events, 4 OPEN and 3 CLOSE.",
                     "The table states that event 7 adds a counter.",
                     "The trace shows that event 17 adds CLOSE."):
            self.assertNotIn('aggregate_order',self.alerts(text),text)
    def test_sequence(self):
        for data in (dict(COUNTS,shared_prefix=True),
                     dict(COUNTS,events=["OPEN"]*4+["CLOSE"]*3),
                     {"cases":[{"events_sent":7,"input_summary":{"open":7}}]},
                     {"cases":[{"events_sent":7,"input_summary":{"open":3,"close":3}}]}):
            self.assertNotIn("aggregate_order",self.alerts("In the trace, event 7 adds OPEN.",data))
    def test_binding(self):
        text="v2 trace: event 7 adds OPEN."
        self.assertNotIn('aggregate_order',self.alerts(text,path="../data.json"))
        self.assertNotIn('aggregate_order',self.alerts(text,wrong=True))
if __name__=="__main__":unittest.main()
