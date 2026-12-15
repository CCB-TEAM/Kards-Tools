import re
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from kards_rules.alignment import Symbols, _match_value
from kards_rules.bytecode import Reader
from kards_rules.compiler import _value
from kards_rules.outputs import SCALARS, check_unknown_returns
from kards_rules.validation import counter_evidence
from kards_rules.analysis import field_only


class Switch(unittest.TestCase):
    @staticmethod
    def parse(end=15, target=14):
        blob = b"\x69" + struct.pack("<HI", 1, end) + b"\x27\x27" + struct.pack("<I", target) + b"\x26\x25\x53"
        return Reader(blob).read(16)[0]

    def test_switch_regenerated_in_evaluation_order(self):
        node = self.parse()
        info = dict(math="__SwitchValue", args=[{"bool": True}, {"int": 0}, {"bool": True}, {"int": 1}])
        names = Symbols()
        _match_value(4, node, info, names)
        self.assertEqual(_value(4, node, info, names), info)
        for invalid in (dict(info, args=info["args"][:-1]), dict(info, math="Array_Get")):
            with self.assertRaises(ValueError):
                _match_value(4, node, invalid, names)

    def test_switch_rejects_bad_exit_and_branch(self):
        with self.assertRaisesRegex(ValueError, "后继"):
            self.parse(target=13)
        with self.assertRaisesRegex(ValueError, "出口"):
            self.parse(end=14)


class TypedOutputs(unittest.TestCase):
    def test_known_methods_only_and_arity(self):
        text = (ROOT / "scripts/kards_rules/experimental/ProbeExtensions.cs").read_text("utf8")
        settings = re.findall(r'\("(\w+)", (\d+), (true|false)\)', text)
        self.assertEqual({name: (int(n), typ == "true") for name, n, typ in settings},
                         {k: (len(pins.split()), "out:num" in pins) for k, pins in SCALARS.items()})
        self.assertNotIn("AddNumberToText", SCALARS)
        self.assertNotIn("DamageMultipleCards", SCALARS)

    def test_number_not_boolean(self):
        name = "MoveCardToTopOfOwnersDeck"
        proof = [dict(fn=name, index=4, slot="out")]
        trial = dict(outputs=[dict(fn=name, index=4, expectedSlots=["out"],
                                   warning=f"[!] {name} 返回 null，输出槽未写入")])
        def run(value):
            return dict(evidence=[dict(fn=name, originalNull=True, forced=value)])
        self.assertTrue(check_unknown_returns(trial, run(0), run(1), proof))
        self.assertFalse(check_unknown_returns(trial, run(False), run(True), proof))
        self.assertFalse(check_unknown_returns(trial, run(1), run(0), proof))

    def test_field_type_and_scope(self):
        row = dict(evidence=[dict(fn="JSON_SetString", typed=True, written=True, target=31, value="2")])
        self.assertTrue(counter_evidence(row, {"JSON_SetString": 1}))
        row["evidence"][0]["value"] = 2
        self.assertFalse(counter_evidence(row, {"JSON_SetString": 1}))
        card = dict(trial=dict(ok=True, counterOnly=True))
        self.assertTrue(field_only(card))
        card["triggers"] = {"event": dict(ok=True, counterOnly=False)}
        self.assertFalse(field_only(card))
        self.assertFalse(field_only({"trial": dict(ok=False, counterOnly=True)}))
