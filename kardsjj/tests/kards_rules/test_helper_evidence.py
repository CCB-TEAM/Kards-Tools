"""Inspect installed code in memory. Synthetic inputs cover failure modes anywhere."""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import helper_evidence as evidence, inventory
from kards_rules.bytecode import decode


class ConservativeEvidence(unittest.TestCase):
    def test_unknown_build_is_never_given_this_mapping(self):
        with patch.object(inventory, "_build", return_value="unknown"), self.assertRaises(ValueError):
            evidence.inspect_helpers()

    def test_can_return_without_write_respects_all_branches_and_stack(self):
        fn = SimpleNamespace(steps={
            0: ("push", 40), 10: ("pop_unless",), 20: ("set",), 30: ("jump", 50),
            40: ("set",), 50: ("return",),
        })
        self.assertTrue(evidence._can_return_without_write(fn, [20]))
        self.assertFalse(evidence._can_return_without_write(fn, [20, 40]))
        fn.steps[0] = ("pop",)
        with self.assertRaises(ValueError):
            evidence._can_return_without_write(fn, [])

    def test_ambiguous_or_changed_call_site_has_no_default(self):
        reference = [dict(fn="AddExample", ctx={"self": True}, args=[{"int": 9}])]
        args = [("const", 9), ("const", False)]
        fn = SimpleNamespace(index=1, issue="", wrapper=False, graph=True,
                             steps={20: ("on", ("self",), ("call", 69, 13, args))})
        match = lambda code: evidence._corresponding_call(code, True, reference, 0, 1, True)
        self.assertEqual(match({1: fn}), (1, 20, "false"))
        self.assertIsNone(match({1: fn, 2: fn}))
        args[-1] = ("const", 0)
        self.assertEqual(match({1: fn})[2], "nonliteral")
        args[0] = ("const", 10)
        self.assertIsNone(match({1: fn}))
        args[:] = [("const", 9)]
        self.assertIsNone(match({1: fn}))


@unittest.skipUnless(inventory.STEAM.is_file(), "local Steam installation required")
class InstalledHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if inventory._build(inventory.STEAM) != evidence.BUILD:
            raise unittest.SkipTest("fixture applies only to build " + evidence.BUILD)
        cls.code = decode(evidence._read(inventory.STEAM))

    def test_helper_record_hash_is_required(self):
        with patch.object(evidence, "DIGEST", "0" * 64), self.assertRaises(ValueError):
            evidence.inspect_helpers()

    def test_pins_callbacks_control_and_damage_result(self):
        result = evidence.inspect_helpers()
        self.assertEqual(result["decoded_routines"], 300)
        self.assertEqual(result["status"], "inferred")
        self.assertFalse(result["live_verified"])
        spawn = result["spawn"]
        indices = {name: (row["routine"], row["output_slot"], row["added_bool_slot"], row["forward_pc"])
                   for name, row in spawn["wrappers"].items()}
        self.assertEqual(indices, {
            "SpawnCardOnBattlefield": (284, 10, 11, 297),
            "SpawnCardInFrontline": (282, 5, 9, 164),
            "SpawnNextToCard": (287, 3, 8, 138),
            "SpawnMultipleCardsOnBattlefield": (286, 5, 7, 2879),
        })
        self.assertEqual((spawn["board_routine"], spawn["likely_enter_routine"]), (285, 90))
        self.assertEqual(spawn["methods"], {"false": 3, "true": 6})
        self.assertEqual((spawn["hand_routine"], spawn["hand_arity"]), (283, 10))
        control = result["control"]
        self.assertEqual((control["take_routine"], control["release_routine"],
                          control["change_routine"]), (291, 237, 42))
        self.assertEqual(control["two_target_outputs"], ["bool", "bool", "object", "object"])
        damage = result["damage"]
        self.assertEqual((damage["routine"], damage["apply_routine"], damage["output_slot"]), (51, 16, 6))

    def test_false_writes_do_not_prove_return_value(self):
        changes = evidence._changes(self.code)
        self.assertEqual({name: len(row["write_pcs"]) for name, row in changes.items()},
                         {"ChangeAttack": 2, "ChangeDefense": 12,
                          "ChangeHeavyArmor": 1, "ChangeKreditCost": 2})
        for row in changes.values():
            self.assertEqual(row["signature"], ["object", "num", "num", "byte", "bool", "out:bool"])
            self.assertEqual((row["output_slot"], row["output_property"]), (5, 1539))
            self.assertEqual(row["literal_writes"], [False])
            self.assertTrue(row["structural_unassigned_return"])
            self.assertFalse(row["return_value_verified"])

    def test_mutations_block_the_inference(self):
        for key, pc, check in ((285, 1884, evidence._spawn), (32, 456, evidence._changes),
                               (51, 410, evidence._damage), (237, 41, evidence._ownership)):
            with self.subTest(routine=key, pc=pc):
                code = dict(self.code)
                code[key] = deepcopy(code[key])
                expr = code[key].steps[pc]
                if key == 237:
                    expr[3][5] = ("const", 1)
                else:
                    code[key].steps[pc] = (*expr[:2], ("const", 0))
                with self.assertRaises(ValueError):
                    check(code)
        with self.assertRaises(ValueError):
            evidence._spawn({k: f for k, f in self.code.items() if k != 284})

    @unittest.skipUnless((evidence.alignment.HOME / "BotData/card-ir.json").is_file(),
                         "pinned local KLink reference required")
    def test_site_comparison_includes_both_selector_values(self):
        result = evidence.summarize_calls()
        if result["reference_sha256"] != "95b223d680cfd073d752e70ba12dc3edf931a0b7c4b7ba986bbdb73b6c060bbb":
            self.skipTest("KLink reference changed")
        by_label = result["call_sites"]
        # The first audit observed 139 IDs / 109 official IDs at 341 sites.
        # Broader operand matching on the same record later found 146 / 116
        # at 353 sites. These changes measure caller matching, not new cards
        # or validated executions. Preserve the original audit as a floor.
        self.assertGreaterEqual(result["spawn_cards"], 139)
        self.assertGreaterEqual(result["spawn_official_cards"], 109)
        selector = by_label["SpawnCardOnBattlefield"]["trailing_values"]
        self.assertGreaterEqual(selector["true"], 214)
        self.assertGreaterEqual(selector["false"], 8)
        self.assertGreaterEqual(sum(by_label[name]["matched_sites"] for name in evidence.SPAWN), 341)
        for name in evidence.SPAWN:
            stats = by_label[name]
            self.assertEqual(sum(stats["trailing_values"].values()), stats["matched_sites"])
        for stats in by_label.values():
            self.assertLessEqual(stats["matched_sites"], stats["reference_sites"])
            self.assertLessEqual(stats["official_cards"], stats["cards"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
