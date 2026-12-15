import sys
from pathlib import Path
import unittest
from copy import deepcopy
from dataclasses import replace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules.alignment import Symbols
from kards_rules.bytecode import Routine
from kards_rules.outputs import unobserved_returns, check_unknown_returns
from kards_rules.validation import observed, reconsider, unresolved_dependencies


class BoolProof(unittest.TestCase):
    def setUp(self):
        ref = self.ref = (3, 0)
        self.names = Symbols(locals={(3, ref): "slot"}, methods={(10, -7): "ChangeAttack"})
        self.fn = Routine(3, 0, 80, 90, -5, (), (), {ref: "bool"}, {
            0: ("dispatch", ("var", (4, 0))),
            10: ("call", 10, -7, [("const", 0)] * 5 + [("var", ref)]),
            40: ("return", ("const", None))
        })
        self.program = {"steps": [{"op": "call", "fn": "ChangeAttack", "bo": 10,
                                   "args": [{"int": 0}] * 5 + [{"scope": "local", "var": "slot"}],
                                   "outs": [{"slot": "slot", "param": 5}]}]}
        self.sig = dict(routine=32, output_slot=5, output_type="bool",
                        signature=["object", "num", "num", "byte", "bool", "out:bool"])
        self.helpers = dict(helpers={"ChangeAttack": self.sig})

    def prove(self):
        return unobserved_returns({3: self.fn}, self.names, self.program, self.helpers)

    def test_unique_local_only(self):
        self.assertEqual(len(self.prove()), 1)
        self.fn = replace(self.fn, outputs=(self.ref,))
        self.assertEqual(self.prove(), [])
        self.fn = replace(self.fn, outputs=(), inputs=(self.ref,))
        self.assertEqual(self.prove(), [])

    def test_read_in_another_branch_disallows_both_values(self):
        self.fn.steps[80] = ("unless", 90, ("call", 10, -12, [("var", self.ref)]))
        self.assertEqual(self.prove(), [])

    def test_output_only_alias_requires_full_coverage_and_unique_trace(self):
        self.fn.steps[30] = self.fn.steps[10]
        body = self.program["steps"]
        body.append(dict(body[0], bo=30))
        self.assertEqual([p["index"] for p in self.prove()], [10, 30])
        self.fn.steps[50] = ("unless", 60, ("var", self.ref))
        self.assertEqual(self.prove(), [])
        del self.fn.steps[50]
        other = replace(self.fn, index=4, steps={10: self.fn.steps[10]})
        self.names.functions[4] = "other"
        self.names.locals[4, self.ref] = "slot"
        self.program["locals"] = {"other": [dict(body[0])]}
        def inspect():
            return unobserved_returns({3: self.fn, 4: other}, self.names, self.program, self.helpers)
        self.assertEqual(inspect(), [])
        other.steps[25] = other.steps.pop(10)
        self.program["locals"]["other"][0]["bo"] = 25
        self.assertEqual(len(inspect()), 3)
        self.program["locals"]["other"].append(dict(op="set", bo=60, dst="otherslot", src=dict(var="slot")))
        self.assertEqual(inspect(), [])

    def test_alias_in_emitted_body_blocks(self):
        self.program["locals"] = {"other": [{"op": "set", "dst": "slot", "src": {"int": 1}}]}
        self.assertEqual(self.prove(), [])

    def test_no_abi_guess(self):
        self.sig["output_slot"] = 4
        self.assertEqual(self.prove(), [])
        self.sig["output_slot"] = 5
        self.fn.types[self.ref] = "byte"
        self.assertEqual(self.prove(), [])

    def test_both_polarities_and_explicit_null_match(self):
        a, b = [dict(evidence=[dict(fn="ChangeAttack", forced=x, originalNull=True)]) for x in (False, True)]
        original = dict(outputs=[dict(fn="ChangeAttack", index=10, expectedSlots=["slot"],
                                      warning="[!] ChangeAttack 返回 null，输出槽未写入")])
        self.assertTrue(check_unknown_returns(original, a, b, self.prove()))
        self.assertFalse(check_unknown_returns(original, a, a, self.prove()))
        self.assertFalse(check_unknown_returns(original, a, b, self.prove() * 2))
        original["outputs"][0]["expectedSlots"] = ["unknown"]
        self.assertFalse(check_unknown_returns(original, a, b, self.prove()))


class Observation(unittest.TestCase):
    def setUp(self):
        self.trial = dict(ok=False, repeatable=True, baseline_equivalent=True, missing=["DamageCard"],
                          status="vm_warning", warnings=["warning"], name="example", entryReached=True,
                          played=True, canPlay=True, before={"d": 1}, after={"d": 0}, extraChange=True,
                          calls=["DamageCard(example#31)"], outputs=[dict(fn="DamageCard", warning="null")])
        self.run = dict(self.trial, mode="damage", ok=True, status="observed_effect",
                        experimental=True, eligible=False, warnings=[], missing=[],
                        evidence=[dict(fn="DamageCard", onBoard=True, before=1, after=0, destroyed=True)])

    def test_replayed_damage_output_keeps_initial_trace(self):
        reconsider(self.trial, [self.run, self.run], [])
        self.assertTrue(self.trial["ok"])
        self.assertFalse(self.trial["eligible"])
        self.assertEqual(self.trial["experiment"]["initial_warnings"], ["warning"])
        self.assertEqual(self.trial["warnings"], ["warning"])

    def test_damage_threshold_must_be_inclusive(self):
        self.run["evidence"][0]["destroyed"] = False
        reconsider(self.trial, [self.run, self.run], [])
        self.assertFalse(self.trial["ok"])

    def test_mismatch_rejected(self):
        self.run["after"] = {"d": 2}
        reconsider(self.trial, [self.run, self.run], [])
        self.assertFalse(self.trial["ok"])

    def test_pending_truncated_and_unverified_dependency(self):
        for change in (dict(choicePending=True), dict(truncated=True), dict(dependencies=["other"]),
                       dict(unimplemented={"<local-ran:unknown>": 1}), dict(unresolvedCalls={"missing": 1})):
            with self.subTest(change=change):
                self.assertFalse(observed(dict(self.run, **change), experimental=True))
        self.assertTrue(unresolved_dependencies(dict(self.run, calls=["Forecast(example#31)"])))

    def test_never_reuse_an_observation_as_live(self):
        self.assertFalse(observed(self.run))
        self.assertTrue(observed(self.run, experimental=True))
        replay = deepcopy(self.run)
        replay["evidence"][0]["after"] = -1
        reconsider(self.trial, [self.run, replay], [])
        self.assertFalse(self.trial["ok"])


if __name__ == "__main__":
    unittest.main()
