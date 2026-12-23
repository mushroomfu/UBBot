"""Public contract tests using generated markers, independent of the private suite."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import importlib.util
import io
import json
import sqlite3
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "evals" / "cannbot"


def module(name):
    spec = importlib.util.spec_from_file_location(name, EVAL / (name + ".py"))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


budget = module("budget_book")
stream = module("tech_support")
feedback = module("feedback")
late = module("late")


class Limits(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "ledger.sqlite"
        self.limits = json.loads((EVAL / "preview-limits.json").read_bytes())["case_budgets"]["limits"]
        self.book = budget.BudgetBook(self.path, self.limits)
        self.card = dict(client="example", opaque_task_id="example", assessment="W02",
                         round=1, arm="candidate", run_id="example")

    def test_retry_after_late_receipt(self):
        self.book.open(self.card, "first")
        self.book.reserve("first", "call", 120000)
        self.book.close("first", 1000)
        restored = budget.BudgetBook(self.path, self.limits)
        with self.assertRaises(budget.Limit):
            restored.open(self.card, "again")
        restored.settle("first", "call", "response", 100000)
        restored.settle("first", "call", "response", 100000)
        with self.assertRaises(budget.Limit):
            restored.settle("first", "call", "response", 50000)
        with self.assertRaises(budget.Limit):
            restored.open(dict(self.card, arm="control"), "again")
        restored.open(self.card, "again")
        with self.assertRaises(budget.Limit):
            restored.reserve("again", "extra", 100001)
        with self.assertRaises(budget.Limit):
            restored.reserve("again", "extra", 1000, 299000)
        restored.reserve("again", "extra", 100000)
        with self.assertRaises(sqlite3.IntegrityError):
            restored.settle("again", "extra", "response", 100000)

    def test_parallel_reservations_cannot_share_balance(self):
        self.book.open(self.card, "first")

        def reserve(index):
            try:
                self.book.reserve("first", str(index), 110000)
                return True
            except budget.Limit:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(reserve, (1, 2))), 1)

    def test_policy_must_not_change(self):
        with self.assertRaises(ValueError):
            budget.BudgetBook(self.path, dict(self.limits, W01=dict(token_limit=350001, timeout_seconds=420)))
        with self.assertRaises(budget.Limit):
            budget.BudgetBook(self.path, dict(self.limits, W01=dict(token_limit=250000, timeout_seconds=420)))

    def test_charge_counts_cache_once(self):
        self.assertEqual(late.amount(dict(cache_read=500, cache_write=10, out=200,
                                          reasoning=150, **{"in": 300})), 1010)


class Delivery(unittest.TestCase):
    def test_timing_and_unchanged_payload(self):
        class SlowStream(io.BytesIO):
            def read1(self, size):
                time.sleep(0.025)
                return super().read1(size)

        for enabled in (True, False):
            wire = io.BytesIO()
            source = b"data: [DONE]\n\n"
            record = {}
            self.assertEqual(stream.buffered_stream(SlowStream(source), wire, enabled, record,
                                                    interval=0.005), source)
            self.assertEqual(wire.getvalue(), b": pending\n\n" * record.get("keepalive_comments", 0))
            self.assertEqual(bool(wire.getvalue()), enabled)

    def test_ungraded_only_by_transport(self):
        for grade in (False, True):
            slot = dict(normal=True, receipts=True, guard=False, quality=grade)
            self.assertIsNone(stream.category(slot))
            self.assertEqual(stream.category(dict(slot, receipts=False)), "unreconciled_telemetry")

    def test_unicode_limit_and_intervention(self):
        for n in (399, 400, 401):
            fields = dict(target_check="验" * n, expected_if_true="one", expected_if_false="two")
            review = feedback.inspection("W04", {"first_suggestion": fields})
            self.assertEqual(review["remaining"]["target_check"], 400 - n)
            self.assertEqual(fields["target_check"], "验" * n)
        fields = dict(target_check="Replay after resume and measure link_state.",
                      expected_if_true="ret=0 count=1 link_state=UP",
                      expected_if_false="ret=0 count=1 link_state=DOWN")
        valid = feedback.inspection("W04", {"first_suggestion": fields})
        invalid = feedback.inspection("W04", {"first_suggestion": dict(fields, expected_if_false="count=0")})
        self.assertGreater(len(invalid["advice"]), len(valid["advice"]))

    def test_scope_advice_does_not_change_draft(self):
        row = {"impact": "cdma_cfg_ctp_vl programs an unexpected value for the index."}
        before = row.copy()
        self.assertTrue(feedback.inspection("W02", {"findings": [row]})["advice"])
        self.assertEqual(before, row)
        self.assertFalse(feedback.inspection("W02", {"findings": [{"impact": "unrelated"}]})["advice"])
