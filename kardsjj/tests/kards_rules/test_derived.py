from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import derived, inventory
from kards_rules.alignment import load_index, HOME
from kards_rules.bytecode import decode
from kards_rules.compiler import literal_cards, compile_current, detect_call_change
from kards_rules.helper_evidence import inspect_helpers


class DerivedValidation(unittest.TestCase):
    def setUp(self):
        self.desc = dict(refs=["fixture"], abi=[dict(name="SpawnCardOnBattlefield", value=True)])
        self.row = dict(dependencies=["fixture"], before=dict(units=[], hands=[[31], []]),
                        after=dict(units=[dict(id=31, name="fixture"), dict(id=56, name="fixture")]),
                        calls=["SpawnCardOnBattlefield(fixture#31)"],
                        evidence=[dict(fn="SpawnCardOnBattlefield", spawned=56, flag=True, method=6)])
        self.methods = {"true": 6, "false": 3}

    def test_self_copy_requires_a_new_instance(self):
        self.assertTrue(derived.verify_entry(self.row, self.desc, self.methods))
        self.row["evidence"][0]["spawned"] = 31
        self.assertFalse(derived.verify_entry(self.row, self.desc, self.methods))

    def test_missing_or_inconsistent_branch_rejected(self):
        for patch in (dict(flag=False), dict(method=3), dict(spawned=29), dict(flag=1)):
            candidate = deepcopy(self.row)
            candidate["evidence"][0].update(patch)
            self.assertFalse(derived.verify_entry(candidate, self.desc, self.methods))
        self.row["evidence"] = []
        self.assertFalse(derived.verify_entry(self.row, self.desc, self.methods))

    def test_dependency_is_nested_expression_not_arbitrary_text(self):
        program = {"steps": [{"args": [{"name": "card_test"}, {"str": "x card_other"}]}],
                   "locals": {"a": [{"values": [{"name": "card_target"}]}]}}
        self.assertEqual(literal_cards(program), ["card_target", "card_test"])

    def test_no_inferred_child_program(self):
        producer = dict(id="first", compiled=True, program_sha256="hash", has_hand_entry=True,
                        literal_cards=["other"], abi_changes=[dict(name="SpawnNextToCard", value=False)])
        target = dict(id="other", compiled=False, has_hand_entry=False, segments=0, sha256="other-hash")
        tasks, consumed = derived.plan([producer, target], set())
        self.assertEqual(consumed, {"first"})
        self.assertEqual(tasks["derived/blocked"]["missing"]["first"], ["other"])
        target["static"] = dict(eligible_for_probe=True, sha256="other-hash")
        tasks, _ = derived.plan([producer, target], set())
        self.assertEqual(tasks["derived/entry"]["static"], ["other"])
        target["static"]["sha256"] = "bad"
        with self.assertRaises(ValueError):
            derived.plan([producer, target], set())


@unittest.skipUnless(inventory.STEAM.exists() and HOME.is_dir(), "requires Steam installation and KLink")
class CurrentSignatures(unittest.TestCase):
    def test_real_call_relocation_and_rejection(self):
        items = inventory.scan()["cards"]
        item = next(c for c in items if c["id"] == "card_event_night_raid")
        fns = decode(inventory.read_record(item))
        helper = inspect_helpers()
        ref = load_index()[0][item["id"]]
        old = deepcopy(ref)
        raw = detect_call_change(fns, ref)
        self.assertTrue(raw["changes"])
        program, names, changes = compile_current(item, fns, ref, helper)
        self.assertEqual(ref, old)
        self.assertEqual(raw["changes"], changes)
        self.assertIn("OnPlayedFromHand", names.entries)
        self.assertIn("card_unit_commandos", literal_cards(program))
        spawn = next(s for s in program["steps"] if s.get("fn") == "SpawnCardOnBattlefield")
        self.assertEqual(len(spawn["args"]), 12)
        self.assertEqual(spawn["args"][-1], {"bool": True})
        with self.assertRaises(ValueError):
            compile_current(item, fns, ref, None)
        helper["spawn"]["wrappers"]["SpawnCardOnBattlefield"]["output_slot"] = 11
        with self.assertRaises(ValueError):
            compile_current(item, fns, ref, helper)


if __name__ == "__main__":
    unittest.main()
