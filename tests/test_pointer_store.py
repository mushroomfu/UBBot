# SPDX-License-Identifier: MulanPSL-2.0
"""Classify C output stores without suppressing actual pointer arithmetic."""
from pathlib import Path
import runpy
import unittest

checks=runpy.run_path(str(Path(__file__).resolve().parents[1]/"skills/ub-workflow/scripts/preflight_w02.py"))

class Pointer(unittest.TestCase):
    def test_output(self):
        for prose in ("With a valid output pointer it writes *out = value.",
                      "valid pointers. *first = 9 and *second = 7",
                      "指针有效，写入 *p = 1。",
                      "The pointer is used to store *out->data = n."):
            self.assertFalse(checks["_pointer_operation"](prose),prose)
    def test_arithmetic(self):
        for text in ("pointer *out = index * width","ptr + index","pointer = 2 * n",
                     "指针地址加上编号","pointer = base plus step", "pointer *p = value + index",
                     "pointer x * y == z", "pointer *base = n. input = slot * step"):
            self.assertTrue(checks["_pointer_operation"](text),text)
    def test_field_dispatch(self):
        f={"trigger_condition":"On success output pointers are writable and id = 7.",
           "rationale":"The stored type changed from a byte to bool.",
           "impact":"The consumer writes *id_out = 7 and *flag_out = 1.",
           "code_anchor":"bool active;"}
        hints=[]
        checks["_numerical"](f,"report","",lambda k,c,m:hints.append(c))
        self.assertFalse(hints)
        f["impact"]="The pointer is computed using index * step."
        checks["_numerical"](f,"report","",lambda k,c,m:hints.append(c))
        self.assertIn("pointer_unit",hints)
        self.assertIn("first_positive",hints)
if __name__=="__main__":unittest.main()
