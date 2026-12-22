# SPDX-License-Identifier: MulanPSL-2.0
import unittest
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).resolve().parents[1]/"skills/ub-workflow/scripts"


class UnitAndRestorationTests(unittest.TestCase):
    def test_address_and_page_are_not_interchangeable(self):
        check = run_path(str(ROOT/"preflight_w02.py"))["_conversion_claims"]
        for line, expected in [
            ("map_pfn_range receives a physical address.", "consumer_unit"),
            ("map_pfn_range receives a page number derived from the physical address.", None),
            ("map_pfn_range does not receive a raw address.", None),
            ("Moving the mapping 100 bytes past the buffer", "mapped_delta"),
            ("The raw computed address moves by 100 bytes before rounding.", None),
        ]:
            warnings = []
            check({"impact":line}, "x", lambda path, code, msg: warnings.append(code))
            self.assertEqual(warnings, [expected] if expected else [])

    def test_write_prerequisites_during_restore(self):
        check = run_path(str(ROOT/"preflight_w04.py"))["_rollback_after_guard"]
        result = "With port1 UP the setter fails; with port1 DOWN it succeeds."
        self.assertTrue(check("restore ip link set port1 up and ethtool -L port1 combined 4", result))
        self.assertFalse(check("restore ethtool -L port1 combined 4, then ip link set port1 up", result))
        self.assertFalse(check("restore ip link set port1 up and ethtool -l port1", result))
        self.assertFalse(check("restore ip link set port1 up and ethtool -L port2 combined 4", result))
        self.assertFalse(check("restore ip link set port1 up and ethtool -L port1 combined 4", "With port1 UP the setter succeeds."))

    def test_mapped_object_and_raw_difference_have_separate_units(self):
        check = run_path(str(ROOT/"preflight_w02.py"))["_mapped_units"]
        for impact, expect in (
            ("remaps the receive queue window 28672 bytes past the intended region", True),
            ("map the page 28 KiB before the expected page", True),
            ("maps a device region starting 28-KiB higher", True),
            ("remaps the VMA 32768 bytes past the intended region", False),
            ("maps the device window 32 KiB higher", False),
            ("does not map the window 28672 bytes past it", False),
            ("maps the wrong page due to a 28672 byte error in the raw term", False),
            ("maps a raw offset to a page 28672 bytes past an input byte", False),
            ("programs a queue pointer 28672 bytes past the intended slot", False),
            ("maps the page 28672 bytes past it", True),
        ):
            for trigger in ("PAGE_SIZE=16384", "PAGE_SIZE=16384 or PAGE_SIZE=4096", ""):
                with self.subTest(impact=impact, trigger=trigger):
                    flags = []
                    check({"impact":impact, "trigger_condition":trigger}, "item",
                          lambda path, code, msg: flags.append(code))
                    self.assertEqual(flags, ["page_multiple"] if expect and trigger == "PAGE_SIZE=16384" else [])

    def test_term_pair_and_delta_are_distinct(self):
        check = run_path(str(ROOT/"preflight_w02.py"))["_term_delta"]
        terms = "Baseline expression idx * old evaluates to 720 bytes, changed expression idx * new evaluates to 900 bytes. "
        for line, flag in (
            (terms + "The raw 900-byte delta is not a page delta.", True),
            (terms + "The raw 180-byte delta is not a page delta.", False),
            (terms + "The raw byte difference is -180 B.", True),
            (terms + "The raw byte difference is +180 B.", False),
            (terms + "This is not the raw 900-byte difference.", False),
            (terms + "The raw byte offset is 900 B.", False),
            (terms + terms + "The raw delta is 720 B.", False),
            ("Changed term is 900 B. The raw difference is 720 B.", False),
            ("Original term is 900 B. Patched term is 720 B. Raw delta is -180 B.", False),
            ("Original offset is 0x100 B. New offset is 0x200 B. Raw delta is 0x200 B.", True),
        ):
            with self.subTest(line=line):
                warnings = []
                check(line, "rationale", lambda path, code, message: warnings.append(code))
                self.assertEqual(warnings, ["term_delta"] if flag else [])

    def test_inventory_is_advisory_and_requires_observed_drivers(self):
        check = run_path(str(ROOT/"preflight_w04.py"))["_module_inventory"]
        for module, lines, expected in [
            ("OTHER", ["drivers=[net_a,transport]"], True),
            ("NET_A", ["drivers = [net_a, transport]"], False),
            ("OTHER", ["drivers=[net_a]", "drivers=[other]"], False),
            ("NET", ["drivers=[net_a,transport]"], True),
            ("BAD", ["driver count=2"], False),
            ("BAD", [], False),
            (None, ["drivers=[net_a]"], False),
        ]:
            with self.subTest(module=module, lines=lines):
                issues=[]
                check(module, {"example":(lines,set())}, lambda *x:issues.append(x))
                self.assertEqual([x[3] for x in issues], ["warning"] if expected else [])

    def test_command_spelling_is_checked_separately_from_readout_fields(self):
        check = run_path(str(ROOT/"preflight_w04.py"))["_inconsistent_setter_key"]
        first="Use ethtool -C port4 tx-usecs 36. Read tx_usecs. "
        for second, flag in [
            ("Restore ethtool -C port4 tx_usecs 18.",True),
            ("Repeat ethtool -C port4 tx-usecs 36, restore ethtool -C port4 tx_usecs 18.",True),
            ("Restore ethtool -C port4 tx-usecs 18.",False),
            ("Read ethtool -c port4 tx_usecs 18.",False),
            ("Run ethtool -C port5 tx_usecs 18.",False),
            ("Run ethtool -C port4 rx-usecs 18.",False),
            ("Record tx_usecs 18.",False),
        ]:
            with self.subTest(second=second):
                self.assertEqual(check(first+second),flag)

    def test_assignment_scope_and_indirect_call(self):
        check = run_path(str(ROOT/"preflight_w02.py"))["_caller_attribution"]
        helper = "static void configure(struct dev *d)\n{\n    d->offset = 42;\n    d->ptr = d->offset + 1;\n}\n"
        caller = "int init(struct dev *d)\n{\n    configure(d);\n    return 0;\n}\n"
        text = "init consumes the d->offset set by configure and derives d->ptr from it."
        for src, detail, expected in (
            (helper + caller, text, True),
            (helper + caller, text.replace("init ", "init() "), True),
            (caller, text, False), (helper, text, False),
            (helper + caller, "init calls configure, which sets d->ptr.", False),
            (helper + caller, text.replace("init ", "configure "), False),
            (helper + caller, text.replace("d->ptr", "d->other"), False),
            (helper + caller.replace("return 0", "return d->ptr"), text, False),
            (helper + caller.replace("configure(d)", "noop(d)"), text, False),
            (helper + caller, "Check whether "+text, False),
        ):
            with self.subTest(src=src,detail=detail):
                self.assertEqual(check(src,detail),expected)

    def test_converted_argument_and_callee(self):
        api=run_path(str(ROOT/"preflight_w02.py"))
        check=api["_converted_argument"]
        source="int move(void) { return install(dst, base >> PAGE_BITS, n); }"
        for line, flag in (
            ("install converts the full address with base >> PAGE_BITS.", True),
            ("install() shifts base >> PAGE_BITS.", True),
            ("move converts the full address with base >> PAGE_BITS.", False),
            ("install receives the PFN computed from base >> PAGE_BITS.", False),
            ("install does not shift base >> PAGE_BITS.", False),
            ("another shifts base >> PAGE_BITS.", False),
        ):
            self.assertEqual(check(source, line),flag,line)

    def test_one_input_is_not_a_universal_page_proof(self):
        check=run_path(str(ROOT/"preflight_w02.py"))["_conversion_claims"]
        for text, expected in (
            ("Maps the wrong physical page for any record_id > 0.", True),
            ("Every idx>0 maps the wrong hardware page.", True),
            ("Maps the wrong physical data page for any non-zero record.", True),
            ("Changes the PFN for all positive keys.", True),
            ("Changes the PFN for this selected input.", False),
            ("Changes the raw byte term for every positive key.", False),
        ):
            issues=[]
            check({"impact":text},"item",lambda path,code,message:issues.append(code))
            self.assertEqual("universal_page" in issues,expected)

    def test_assignment_addend_is_not_the_full_value(self):
        check=run_path(str(ROOT/"preflight_w02.py"))["_partial_assignment"]
        source="port->slot = base + HEADER + stride * key;"
        claim="The patched term is assigned to port->slot."
        self.assertTrue(check(source,claim))
        self.assertFalse(check("port->slot = key * stride;",claim))
        self.assertFalse(check(source,claim.replace("assigned to","added into")))
        self.assertFalse(check(source,claim.replace("slot","next")))
        self.assertFalse(check(source,claim.replace("is assigned","is not assigned")))
