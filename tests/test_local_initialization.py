# SPDX-License-Identifier: MulanPSL-2.0
"""A branch-local first write warrants inspection, never an automatic edit."""
import copy
from pathlib import Path
import runpy
import unittest

module = Path(__file__).resolve().parents[1] / "skills/ub-workflow/scripts/native_edit_review.py"
if not module.is_file():
    module = Path(__file__).resolve().with_name("native_edit_review.py")
review = runpy.run_path(str(module))
inspect = review["_conditional_local_changes"]
init = "payload = locate(reader, &cursor);"
suffix = """
    if (cursor[0] == 0) {
        int code = evaluate(payload, mode);
        if (code != 0) {
            return code;
        }
    }
    return 0;
"""
decls = "char *payload;\n    char *cursor;"
split = """
    if (shortcut) {
        if (ready) {
            return 0;
        }
        cursor = reader;
    } else {
        payload = locate(reader, &cursor);
        if (!payload) {
            return -1;
        }
    }
"""


def function(code, ending=suffix, variables=decls):
    return "static int handle(char *reader, int mode)\n{\n    " + variables + "\n    " + code + "\n" + ending + "}\n"


class LocalBranch(unittest.TestCase):
    def notices(self, code=split, ending=suffix, variables=decls, original=None, path="sample.c"):
        src = function(init + " if (!payload) { return -1; }", ending, variables) if original is None else original
        before, after = {path: src}, {path: function(code, ending, variables)}
        frozen = copy.deepcopy((before, after))
        response = list(inspect(before, after))
        self.assertEqual(frozen, (before, after))
        return response

    def test_branch_with_partial_return(self):
        issue, = self.notices()
        self.assertEqual(issue["level"], "warning")
        self.assertEqual(issue["code"], "conditional_local_initialization")
        self.assertTrue(all(s in issue["message"] for s in ["handle", "payload"]))
        self.assertNotIn("locate(", issue["message"])

    def test_true_arm_and_missing_else(self):
        for code in ["if (flag) { " + init + " }", "if (flag) { " + init + " } else { cursor = reader; }"]:
            with self.subTest(code=code):
                self.assertEqual(len(self.notices(code)), 1)

    def test_integer_local_and_header(self):
        before = {"index.h": "int pick(int ok)\n{\n int n;\n n = next();\n accept(n);\n}\n"}
        after = {"index.h": before["index.h"].replace("n = next();", "if (ok) { n = next(); }")}
        issue, = list(inspect(before, after))
        self.assertEqual(issue["path"], "index.h")

    def test_ordinary_review_is_idempotent(self):
        before = {"sample.c": function(init)}
        after = {"sample.c": function(split)}
        seen = copy.deepcopy((before, after))
        first = review["inspect_changes"](before, after, [])
        second = review["inspect_changes"](before, after, [])
        self.assertEqual(first, second)
        self.assertEqual([r for r in first if r["code"] == "conditional_local_initialization"], self.notices())
        self.assertEqual((before, after), seen)

    def test_both_branches_write(self):
        for code in [split.replace("cursor = reader;", init), split.replace("cursor = reader;", "payload = reader;")]:
            self.assertFalse(self.notices(code))

    def test_early_exit_does_not_fall_through(self):
        for end in ["return 0;", "goto out;", "exit(2);", "return fail(reader);", "abort();"]:
            self.assertFalse(self.notices(split.replace("cursor = reader;", end)))

    def test_initialized_prior_to_branch(self):
        self.assertFalse(self.notices("payload = reader;\n" + split))
        self.assertFalse(self.notices(variables="char *payload = NULL;\n    char *cursor;"))
        self.assertFalse(self.notices(variables="static char *payload;\n    char *cursor;"))

    def test_common_reassignment_and_guarded_use(self):
        endings = ["payload = reader; consume(payload);", "if (shortcut) { consume(payload); }",
                   "if (!shortcut && evaluate(payload, mode)) { return 1; }",
                   "if (!shortcut) { evaluate(payload, mode); }",
                   "if (shortcut) return 0; consume(payload);"]
        for ending in endings:
            with self.subTest(ending=ending):
                self.assertFalse(self.notices(ending=ending))

    def test_address_size_member_and_macro_are_not_value_reads(self):
        for end in ["fill(&payload);", "int n = sizeof(payload);", "verify(hdr->payload);", "TEST(payload);",
                    "int length = sizeof(evaluate(payload, 1));", "char *payload2 = reader; consume(payload2);"]:
            self.assertFalse(self.notices(ending=end))

    def test_old_conditional_write_or_changed_call(self):
        self.assertFalse(self.notices(original=function(split.replace("ready", "done"))))
        self.assertFalse(self.notices(original=function(init, suffix.replace("evaluate", "previous"))))
        self.assertFalse(self.notices(original=function(init.replace("reader", "other"))))

    def test_unsupported_paths_and_missing_context(self):
        for code in [split.replace("cursor = reader;", "prepare(&payload);"), split + "\n#ifdef FEATURE\n#endif",
                     split.replace("cursor = reader;", "for (;;) { break; }"),
                     split.replace("cursor = reader;", "int payload;"), split.replace("} else {", "else {")]:
            self.assertFalse(self.notices(code))
        self.assertFalse(self.notices(original="int handle(void);"))
        self.assertFalse(self.notices(original=function(init) * 2))
        self.assertFalse(self.notices(path="sample.py"))
        self.assertFalse(self.notices(path="sample.cc"))

    def test_strings_comments_and_whitespace(self):
        self.assertFalse(self.notices(ending='// eval(payload);\n puts("eval(payload)");'))
        self.assertFalse(self.notices(ending="/* int s = check(payload); */ return 0;"))
        self.assertEqual(len(self.notices(split.replace(init, "payload /* comment */ = locate( reader, &cursor );"))), 1)

    def test_overlong_or_ambiguous_definition_skipped(self):
        self.assertFalse(self.notices(code=split + " " * 16500))
        self.assertFalse(self.notices(code=split + " " * 1048576))
        self.assertFalse(self.notices(variables=decls + "\n    int payload;"))
        self.assertFalse(self.notices(original="static int other(void) {\n" + init + "\n}\n"))


if __name__ == "__main__":
    unittest.main()
