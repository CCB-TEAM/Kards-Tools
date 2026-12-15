from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import array_evidence as evidence, helper_evidence, inventory, alignment, validation
from kards_rules.bytecode import decode
from kards_rules.experimental import probe_experimental


def sample():
    def call(fn,i,src,var):
        return dict(op="call", i=i, fn=fn,
                    args=[{"int": 31}, {"str": "setTrace"}, src, {"var":var,"scope":"local"}],
                    outs=[{"param": 3, "slot": var}])
    steps = [dict(op="setArray", i=10, dst="input", dst_scope="local",
                  values=[{"int": 2}, {"int": -2}, {"int": 2}]),
             call("JSON_SetIntArray",20,{"var":"input","scope":"local"},"replaced"),
             dict(op="jumpIfNot", i=25, cond=dict(var="replaced",scope="local"),to=40),
             dict(op="return",i=30),
             call("JSON_AddToIntArray",40,{"int":5},"appended"),
             dict(op="jumpIfNot", i=45, cond=dict(var="appended",scope="local"),to=60),
             call("JSON_AddToIntArray",50,{"int":7},"again"),
             dict(op="return",i=60)]
    return dict(definition=dict(type="order",kredits=4,usedTriggers=["OnPlayedFromHand"]),
                entrypoints={"OnPlayedFromHand":10}, steps=steps)


@unittest.skipUnless(inventory.STEAM.is_file(), "requires local helper code")
class ArrayDeclarations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code = decode(helper_evidence.reviewed_export(inventory.STEAM)[0])

    def test_distinguish_all_three_array_setters_and_appender(self):
        results = evidence.helpers(self.code)
        self.assertEqual(results["JSON_SetIntArray"]["routine"], 204)
        self.assertEqual(results["JSON_AddToIntArray"]["routine"], 189)
        for label, flag in evidence.KINDS.items():
            self.assertIs(results[label]["literal_writes"][0], flag)
            self.assertFalse(results[label]["structural_unassigned_return"])

    def test_modified_loop_conversion_and_return_are_rejected(self):
        for k, pc, node in ((204, 253, self.code[202].steps[253]), (204, 148, ("jump", 612)),
                            (204, 522, (*self.code[204].steps[522][:2], ("const", True))),
                            (189, 476, (*self.code[189].steps[476][:2], ("const", False))),
                            (189, 62, ("unless", 427, self.code[189].steps[62][2]))):
            copy = deepcopy(self.code)
            copy[k].steps[pc] = node
            with self.subTest(routine=k, pc=pc), self.assertRaises(ValueError):
                evidence.helpers(copy)


@unittest.skipUnless(alignment.HOME.is_dir(), "requires independent local kernel")
class ArrayOperations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.row = probe_experimental(["demo"], {"demo": sample()}, mode="counters")[0]
        cls.expected = {"JSON_SetIntArray": 1, "JSON_AddToIntArray": 2}

    def test_legacy_side_effect_and_actual_return_are_separate(self):
        result = self.row
        self.assertTrue(validation.counter_evidence(result, self.expected))
        self.assertEqual(result["steps"][-7:], [10, 20, 25, 40, 45, 50, 60])
        self.assertEqual([e["returned"] for e in result["evidence"]], [False, True, True])
        self.assertEqual(result["evidence"][-1]["value"], [2, -2, 2, 5, 7])
        self.assertIn("appended = True", result["outputs"][1]["write"])
        again = probe_experimental(["demo"], {"demo": sample()}, mode="counters")[0]
        self.assertEqual(result, again)

    def test_readback_receipt_and_write_must_agree(self):
        for slot, field, value in ((0,"value", [2,-2]), (0,"input",[2,-2,True]), (0,"returned",0),
                                   (1,"before",[]), (1,"returned",False), (2,"typed",False)):
            row = deepcopy(self.row)
            row["evidence"][slot][field] = value
            with self.subTest(slot=slot, field=field):
                self.assertFalse(validation.counter_evidence(row, self.expected))
        altered = deepcopy(self.row)
        altered["outputs"][0]["write"] = "replaced = True"
        self.assertFalse(validation.counter_evidence(altered, self.expected))

    def test_empty_replacement_and_invalid_elements(self):
        pg = sample()
        pg["steps"][0]["values"] = []
        row = probe_experimental(["demo"], {"demo": pg}, mode="counters")[0]
        self.assertEqual(row["evidence"][0]["value"], [])
        self.assertTrue(validation.counter_evidence(row, self.expected))
        pg["steps"][0]["values"] = [{"str": "7"}]
        row = probe_experimental(["demo"], {"demo": pg}, mode="counters")[0]
        self.assertFalse(validation.counter_evidence(row, self.expected))
        self.assertFalse(row.get("ok"))
