# SPDX-License-Identifier: MulanPSL-2.0
"""Local feedback only. Every example uses a tiny self-contained source file."""
import copy
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

src = Path(__file__).resolve().parents[1] / "engines/verified/review_feedback.py"
spec = importlib.util.spec_from_file_location("proof",src)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

BODY = """int run_job(int key)
{
    struct record *job = find_job(key);
    if (!job)
        return -1;
    return job->state;
}
"""
OLD = """void flush_jobs(int key)
{
    log_job(key);
    reset_job(key);
}
"""
NEW = OLD.replace("    reset_job(key);\n","")


class Locations(unittest.TestCase):
    def check_draft(self, old=None, current=BODY, window="3-6", explanation=None):
        files={"fixture/revisions/v2/jobs.c":current}
        row=dict(evidence_location="revisions/v2/jobs.c:"+window, rationale=explanation or
                 "v2 run_job calls find_job and tests the result before accessing job->state.")
        if old:
            files["fixture/revisions/v1/jobs.c"]=old
            row.update(v1_evidence_location="revisions/v1/jobs.c:1-4",invalidated_by_version_change=True)
        draft={"claim_verdicts":{"key":row}}
        original=copy.deepcopy(draft)
        seen=[]
        def read(_,key):
            seen.append(key)
            return files.get(key)
        with patch.object(module._PublicFiles,'read',read):
            notes=module.inspect(Path("."),"W03",draft)
        self.assertEqual(draft,original)
        self.assertFalse(set(seen)-set(files)-{"fixture/existing_findings.json"})
        for item in notes:
            self.assertEqual(set(item),{"path","message","code"})
            if item['code'] in ('contrast_action','value_source_range'):
                self.assertNotRegex(item['message'],r"find_job|reset_job|run_job|jobs\.c|\d+-\d+")
        return {q['code'] for q in notes}

    def test_required_links(self):
        self.assertNotIn("value_source_range",self.check_draft())
        for window in ('4-6','3-5','4-5'):
            self.assertIn("value_source_range",self.check_draft(window=window))
        explicit=BODY.replace('!job','job == NULL')
        self.assertIn("value_source_range",self.check_draft(current=explicit,window='4-6'))

    def test_no_invented_binding(self):
        for change in (
                BODY.replace("job->state","other->state"),
                BODY.replace("    return job->state;","    job = next(key);\n    return job->state;"),
                BODY.replace("!job","!other"),
                BODY.replace("if (!job)","if (job)"),
                BODY.replace("return -1;","record(key);"),
                BODY.replace("if (!job)","#ifdef OTHER\n    if (!job)\n#endif")):
            self.assertNotIn("value_source_range",self.check_draft(current=change,window='4-6'))
        self.assertNotIn("value_source_range",self.check_draft(window='4-6',explanation="v2 run_job has an early return."))

    def test_actions(self):
        common=dict(old=OLD,current=NEW,window='1-3')
        text="v1 flush_jobs calls log_job and reset_job. v2 flush_jobs calls log_job."
        self.assertIn("contrast_action",self.check_draft(**common,explanation=text))
        for suffix in (" v2 flush_jobs no longer calls reset_job."," v2 flush_jobs omits the second action.",
                       " v2 flush_jobs 不再调用后一个函数。"):
            self.assertNotIn("contrast_action",self.check_draft(**common,explanation=text+suffix))
        replaced = OLD.replace("reset_job","queue_job")
        self.assertNotIn("contrast_action",self.check_draft(
            OLD,replaced,"1-4",text + " v2 flush_jobs calls queue_job."))
        self.assertIn("contrast_action",self.check_draft(OLD,replaced,"1-4",text))
        self.assertNotIn("contrast_action",self.check_draft(OLD,OLD,"1-4",text))
        self.assertNotIn("contrast_action",self.check_draft(OLD,NEW.replace('flush_jobs','other'),"1-3",text))


class Scope(unittest.TestCase):
    def inspect(self,sentence):
        doc={"findings":[{"impact":sentence}]}
        raw=copy.deepcopy(doc)
        with patch.object(module._PublicFiles,'read',return_value=None):
            hints=module.inspect(Path("."),"W02",doc)
        self.assertEqual(doc,raw)
        return {hint['code'] for hint in hints}
    def test_external_definition(self):
        for claim in ("Adding <vendor/queue.h> alone would provide the aliases.",
                      "Restoring <other.h> does not define these names.",
                      "恢复 <lib.h> 一定会定义该类型。"):
            self.assertIn("provider_assumption",self.inspect(claim))
        for limit in ("Restoring <lib.h> alone cannot guarantee these names.",
                      "If the SDK version is pinned, adding <lib.h> can define the type.",
                      "The consumer will not compile with the stated headers.",
                      "恢复 <lib.h> 不能保证这些类型存在。"):
            self.assertNotIn("provider_assumption",self.inspect(limit))

class Configurations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=src.parents[2]/"skills/ub-workflow/scripts/preflight_w02.py"
        spec=importlib.util.spec_from_file_location("operands",path)
        cls.m=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.m)

    def test_domain(self):
        for phrase in ("valid ids are 0 through 7.","indices range from 1 to 4","slots run from 2 to 9 inclusive"):
            self.assertTrue(self.m._explicit_id_interval(phrase))
        for phrase in ("valid ids are 7 through 0.","modes are 0 through 2.","ids are 1","control: ids are 0 through 9","as a control, valid ids are 1 through 2",
                       "invalid ids are 1 through 3","ids range from -1 to 4."):
            self.assertFalse(self.m._explicit_id_interval(phrase))

    def test_scope(self):
        for statement in ("under abi32, unit = 8 bytes. both revisions add 24 bytes to base.",
                          "on host_8. both implementations return (base + 32) >> 3."):
            self.assertTrue(self.m._explicit_comparison(statement))
        for statement in ("on host_8. both implementations return different values 3 and 7.",
                          "under abi32. both versions do not store 16.",
                          "with rows = 3. only one implementation yields 9.",
                          "both versions return 8 bytes.", "on test_2.\nboth versions add 4.",
                          "for config2. both versions return 4 or 9.", "with r7. both versions yield 7 and 3.","on host2. both implementations return item4."):
            self.assertFalse(self.m._explicit_comparison(statement))

    def test_advice(self):
        codes=[]
        w=lambda path,name,detail:codes.append(name)
        stub={"trigger_condition":"valid ids are 0 through 3. idx = 2","code_anchor":"ptr + idx * stride",
              "rationale":"old stride 8 bytes. under abi32. both versions add 16 bytes to base.",
              "impact":"pointer offset 24 bytes."}
        self.m._numerical(stub,"finding","",w)
        self.assertNotIn("id_domain",codes)
        self.assertNotIn("control",codes)
        self.assertIn("first_positive",codes)
        stub.update(trigger_condition="ids are 4 through 0. idx = 2",rationale="old stride 8 bytes.")
        codes.clear()
        self.m._numerical(stub,"finding","",w)
        self.assertIn("id_domain",codes)
        self.assertIn("control",codes)

if __name__=="__main__":unittest.main()
