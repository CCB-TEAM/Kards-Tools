"""Output classification and cross-checks against real, local call sites."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, extra_signatures as extra, helper_evidence, inventory, more_helpers
from kards_rules.bytecode import Routine, decode


def dummy(steps):
    return Routine(1, 0, 3, 3, None, (), ((3, 0),), {(3, 0): "bool"}, steps)


class OutputClassification(unittest.TestCase):
    def test_no_write_or_only_partial_write_is_never_a_fixed_value(self):
        target = ("var", (3, 0))
        assignment = ("set", target, ("const", False))
        for steps in ({0: ("return",)},
                      {0: ("unless", 2, ("var", (1, 0))), 1: assignment, 2: ("return",)},
                      {0: assignment, 1: ("call", 69, 5, [target]), 2: ("return",)},
                      {0: assignment, 1: ("set", target, ("const", True)), 2: ("return",)}):
            row = extra._output(dummy(steps))
            self.assertEqual(row["output_mode"], "unknown")
            self.assertIsNone(row["fixed_value"])
        row = extra._output(dummy({0: assignment, 1: ("return",)}))
        self.assertEqual(row["output_mode"], "fixed_literal")
        self.assertIs(row["fixed_value"], False)
        with self.assertRaises(ValueError):
            extra._output(dummy({0: ("set", target, ("const", 0)), 1: ("return",)}))


@unittest.skipUnless(inventory.STEAM.is_file(), "local Steam installation required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if inventory._build(inventory.STEAM) != helper_evidence.BUILD:
            raise unittest.SkipTest("new shared record requires separate review")
        cls.code = decode(helper_evidence._read(inventory.STEAM))
        cls.rows = extra._helpers(cls.code)

    def test_known_literal_writes_and_conditional_json(self):
        self.assertEqual(len(self.rows), 32)
        results = {
            "MoveCardToTopOfOwnersDeck": (218, 85, 0), "MoveMultipleCardsToTopOfOwnersDeck": (219, 350, 0),
            "GiveKreditsBySide": (169, 41, False), "JSON_SetString": (205, 163, True),
            "SetCountdown": (271, 114, False), "RemoveCardFromBoard": (243, 124, False),
            "RemoveBond": (241, 209, 0),
        }
        self.assertEqual(set(results), {name for name, row in self.rows.items()
                                        if row["output_mode"] == "fixed_literal"})
        for name, (routine, pc, value) in results.items():
            row = self.rows[name]
            self.assertEqual((row["routine"], row["write_pcs"]), (routine, [pc]))
            self.assertIs(type(row["fixed_value"]), type(value))
            self.assertEqual(row["fixed_value"], value)
            self.assertFalse(row["structural_unassigned_return"] or row["return_value_verified"])
        clear = self.rows["JSON_Clear"]
        self.assertEqual((clear["routine"], clear["output_mode"], clear["computation"]),
                         (191, "computed", "key_exists_before_clear"))
        self.assertIsNone(clear["fixed_value"])

    def test_missing_writes_and_multiple_exits_stay_unknown(self):
        for name in ("ShuffleDeckBySide", "MakeCardsFight", "SuppressUnit", "SuppressMultipleUnits",
                     "CustomAbilityAdd", "CustomAbilityRemove", "MakeVeteran", "GotchaTriggered"):
            row = self.rows[name]
            self.assertEqual(row["output_mode"], "unknown")
            self.assertTrue(row["structural_unassigned_return"])
        self.assertEqual(self.rows["SuppressUnit"]["write_pcs"], [])
        self.assertEqual(self.rows["SuppressMultipleUnits"]["write_pcs"], [1268])
        self.assertEqual(self.rows["RemoveBlitz"]["output_slot"], 1)
        self.assertEqual(self.rows["PlayCardDirectlyFromHand"]["output_slot"], 3)
        self.assertEqual(self.rows["GiveShock"]["routine"], 173)
        hand = self.rows["DiscardCardFromHand"]
        self.assertEqual((hand["notification_flag_slot"], hand["bypass_check_flag_slot"]), (2, 3))
        self.assertEqual(hand["literal_writes"], [False, True])
        self.assertEqual(hand["output_mode"], "unknown")

    def test_keywords_need_key_delta_flag_and_source(self):
        self.assertEqual(self.rows["GiveBond"]["routine"], 165)
        self.assertEqual(self.rows["GiveMobilize"]["write_pcs"], [257])
        self.assertEqual(self.rows["GiveMobilize"]["output_mode"], "unknown")
        self.assertEqual(self.rows["RemoveSalvage"]["output_slot"], 2)
        for key, pc, index, changed in ((165, 1073, 5, ("const", "shock")),
                                         (254, 662, 1, ("const", 1)),
                                         (172, 661, 2, ("var", (602, 0))),
                                         (241, 0, 4, ("const", 0))):
            with self.subTest(key=key):
                code = dict(self.code)
                code[key] = deepcopy(code[key])
                code[key].steps[pc][3][index] = changed
                with self.assertRaises(ValueError):
                    extra._helpers(code)

    def test_changed_forwarding_or_wrong_receiver_fails(self):
        for key, pc, index, changed in ((219, 253, 3, ("const", False)),
                                        (210, 1025, 5, ("const", False)),
                                        (290, 20, 2, ("var", (1539, 0)))):
            with self.subTest(key=key):
                code = dict(self.code)
                code[key] = deepcopy(code[key])
                code[key].steps[pc][3][index] = changed
                with self.assertRaises(ValueError):
                    extra._helpers(code)

    @unittest.skipUnless((alignment.HOME / "BotData/card-ir.json").is_file(), "KLink reference required")
    def test_real_output_types_and_caller_counts(self):
        if alignment.load_index()[1] != more_helpers.IR_DIGEST:
            self.skipTest("KLink reference changed")
        report = extra.inspect_extra_signatures(check_callers=True)
        self.assertEqual(report["status"], "inferred")
        self.assertFalse(report["live_verified"])
        counts = report["call_sites"]
        for name, minimum in (("MoveCardToTopOfOwnersDeck", 20), ("ShuffleDeckBySide", 18),
                              ("GiveKreditsBySide", 51), ("JSON_SetString", 21), ("MakeCardsFight", 11),
                              ("SuppressUnit", 16), ("CustomAbilityAdd", 89), ("CustomAbilityRemove", 58)):
            self.assertGreaterEqual(counts[name]["single_use_in_caller"], minimum)
        self.assertGreater(counts["JSON_Clear"]["typed_outputs"], counts["JSON_Clear"]["single_use_in_caller"])
        for name in report["helpers"]:
            row = counts[name]
            self.assertEqual(row["output_mismatch"], 0)
            self.assertLessEqual(row["full_record_sites"], row["same_pc"])
            self.assertLessEqual(row["same_pc"], row["matched_sites"])
            self.assertLessEqual(row["matched_sites"], row["reference_sites"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
