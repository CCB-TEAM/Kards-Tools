from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, helper_evidence, inventory, result_slots as slots
from kards_rules.bytecode import decode
from kards_rules.kernel_bridge import probe_candidates, TAKE


@unittest.skipUnless(inventory.STEAM.is_file(), "requires the local client declarations")
class OutputDeclarations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code = decode(helper_evidence.reviewed_export(inventory.STEAM)[0])

    def test_evidence_includes_short_circuit_exits_and_order(self):
        observed = slots.declarations(self.code)
        self.assertEqual({k: (d["routine"], d["slots"]) for k, d in observed.items()},
                         {slots.DRAW: (64, [5]), slots.MOVE: (102, [4, 5, 6]),
                          slots.HAND: (283, [9]), slots.DECK: (281, [10]), slots.BOARD: (284, [10])})
        self.assertEqual(observed[slots.MOVE]["types"], ["bool", "byte", "num"])
        self.assertEqual({k for k, d in observed.items() if any(d["may_skip"])}, {slots.HAND, slots.DECK})

    def test_output_flow_must_match(self):
        for method, pc in [(64, 539), (283, 549), (284, 447), (102, 634), (281, 1178)]:
            code = deepcopy(self.code)
            node = code[method].steps[pc]
            code[method].steps[pc] = (*node[:2], ("const", -999))
            with self.subTest(method=method), self.assertRaises(ValueError):
                slots.declarations(code)


def sample(count, explicit):
    slot = dict(var="cards", scope="local", element_type="Int")
    draw = dict(op="call", fn=slots.DRAW, i=10, args=[{"int": 31}, {"int": 1}, {"int": count},
                                                   {"bool": False}, {"bool": False}, slot, {"int": 0}])
    if explicit:
        draw["outs"] = [dict(param=5, slot="cards")]
    size = dict(call="Array_Length", args=[slot], ctx={"obj": "/Script/Engine.Default__KismetArrayLibrary"})
    steps = [draw, dict(op="jumpIfNot", cond={"math": "EqualEqual_IntInt", "args": [size, {"int": 2}]},
                        i=20, to=50),
             dict(op="call", fn=TAKE, args=[{"int": 42}, {"int": 31}], i=30), dict(op="return", i=50)]
    return dict(definition=dict(type="order", kredits=4, usedTriggers=["OnPlayedFromHand"]),
                entrypoints={"OnPlayedFromHand": 10}, steps=steps)


@unittest.skipUnless(alignment.HOME.is_dir(), "requires the isolated kernel")
class ConsumedSlots(unittest.TestCase):
    def test_drawing_and_consuming_the_list_are_separate(self):
        inputs = {"explicit": sample(2, True), "omitted": sample(2, False), "one": sample(1, True)}
        rows = probe_candidates(list(inputs), inputs, repair_dispatch=True)
        self.assertEqual(probe_candidates(list(inputs), inputs, repair_dispatch=True), rows)
        self.assertEqual([x["after"]["hands"][0] for x in rows], [[3, 4, 5], [3, 4, 5], [3, 4]])
        self.assertEqual([x["after"]["units"][1]["owner"] for x in rows], [1, 2, 2])
        self.assertEqual([30 in x["steps"] for x in rows], [True, False, False])
        self.assertEqual(rows[0]["outputs"][0]["expectedSlots"], ["cards"])
        self.assertFalse(rows[1]["outputs"])
        self.assertTrue(all(x["ok"] and not x["warnings"] and x["after"]["kredits"] == 8 for x in rows))
