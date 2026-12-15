"""Read-only typed output checks for the installed helper candidate."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, helper_evidence, inventory, more_helpers as more
from kards_rules.bytecode import decode


@unittest.skipUnless(inventory.STEAM.is_file(), "local Steam installation required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if inventory._build(inventory.STEAM) != helper_evidence.BUILD:
            raise unittest.SkipTest("new shared function record requires review")
        cls.code = decode(helper_evidence._read(inventory.STEAM))

    def test_normal_completion_writes_typed_literals(self):
        evidence = more.inspect_more_helpers()
        self.assertEqual(evidence["status"], "inferred")
        self.assertFalse(evidence["live_verified"])
        hand = evidence["helpers"]["selectTargetFromHand"]
        self.assertEqual((hand["routine"], hand["output_slot"], hand["write_pcs"]), (266, 1, [45]))
        self.assertEqual(hand["signature"], ["num", "out:num"])
        self.assertIs(type(hand["literal_writes"][0]), int)
        self.assertEqual(hand["literal_writes"][0], 0)
        self.assertFalse(hand["return_value_verified"])
        for name, index, kind in (("JSON_SetInt", 203, "num"), ("JSON_SetBool", 201, "bool")):
            field = evidence["helpers"][name]
            self.assertEqual(field["signature"], ["object", "string_like", kind, "out:bool"])
            self.assertEqual((field["routine"], field["output_slot"], field["write_pcs"]), (index, 3, [163]))
            self.assertIs(field["literal_writes"][0], True)
            self.assertFalse(field["return_value_verified"] or field["structural_unassigned_return"])
            self.assertEqual(len(field["other_same_signature"]), 2)

    def test_false_is_not_an_integer_zero_and_true_is_not_one(self):
        for key, pc, changed in ((266, 45, False), (201, 163, 1), (203, 163, False)):
            with self.subTest(key=key):
                code = dict(self.code)
                fn = code[key] = deepcopy(code[key])
                fn.steps[pc] = (*fn.steps[pc][:2], ("const", changed))
                with self.assertRaises(ValueError):
                    more._helpers(code)

    def test_changed_receiver_or_ambiguous_setter_rejected(self):
        code = dict(self.code)
        hand = code[266] = deepcopy(code[266])
        hand.steps[0] = ("on", ("member", 0), hand.steps[0][2])
        with self.assertRaises(ValueError):
            more._helpers(code)
        code = dict(self.code)
        code[1000] = code[201]
        with self.assertRaises(ValueError):
            more._helpers(code)

    @unittest.skipUnless((alignment.HOME / "BotData/card-ir.json").is_file(), "old KLink reference required")
    def test_scalar_and_callback_sites_in_the_installed_client(self):
        if alignment.load_index()[1] != more.IR_DIGEST:
            self.skipTest("KLink reference has changed")
        report = more.inspect_more_helpers(check_callers=True)["call_sites"]
        for name, matched in (("selectTargetFromHand", 32), ("JSON_SetBool", 88), ("JSON_SetInt", 113)):
            site = report[name]
            self.assertEqual(site["matched_sites"], matched)
            self.assertEqual(site["typed_outputs"], matched)
            self.assertEqual(site["single_use_in_caller"], matched)
            self.assertGreater(site["full_record_sites"], 0)
            self.assertLessEqual(site["full_record_sites"], site["same_pc"])
        hand = report["selectTargetFromHand"]
        self.assertEqual(hand["hand_selected_callbacks"], hand["full_record_sites"])
        self.assertEqual(hand["card_id_inputs"], hand["full_record_sites"])
        self.assertGreater(hand["hand_target_filters"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
