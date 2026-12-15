"""Same-build argument refresh may never carry old executable constants forward."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import inventory
from kards_rules.alignment import HOME, align, load_index
from kards_rules.bytecode import decode
from kards_rules.compiler import compile_current
from kards_rules.pipeline import helper_status


@unittest.skipUnless(inventory.STEAM.is_file() and HOME.is_dir(), "requires offline sources")
class Evolution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inv = inventory.scan()
        if inv["source"]["steam_build"] != "27198077":
            raise unittest.SkipTest("local build changed")
        cls.items = {r["id"]: r for r in inv["cards"] if r["status"] == "matched"}
        cls.index, _ = load_index()
        cls.h = helper_status(inventory.STEAM)

    def parts(self, key):
        item = self.items["card_" + key]
        return item, decode(inventory.read_record(item)), self.index[item["id"]]

    def test_typed_numbers_and_switch_are_fresh_and_reproducible(self):
        for key, old, current, count in (("event_out_of_the_sun", 2, 1, 1),
                                         ("event_surprise_engagement", -2, -3, 2),
                                         ("unit_102_rifles", False, True, 1)):
            with self.subTest(card=key):
                item, body, hints = self.parts(key)
                original = deepcopy(hints)
                with self.assertRaises(ValueError):
                    align(body, hints)
                a, labels, changes = compile_current(item, body, hints, self.h)
                self.assertFalse(changes)
                self.assertEqual(len(labels.scalar_changes), count)
                for delta in labels.scalar_changes:
                    self.assertEqual((delta["previous"], delta["current"]), (old, current))
                    step, = (s for s in a["steps"] if s["bo"] == delta["pc"])
                    self.assertEqual(step["args"][delta["parameter"]], {delta["kind"]: current})
                    self.assertIs(type(delta["current"]), type(current))
                self.assertEqual(hints, original)
                self.assertEqual(a, compile_current(item, body, hints, self.h)[0])

    def test_signature_and_other_unexplained_changes_block(self):
        item, body, hints = self.parts("event_out_of_the_sun")
        for bad in (None, {"status": "unavailable"}, {"status": "inferred", "spawn": {}}):
            with self.assertRaises(ValueError):
                compile_current(item, body, hints, bad)
        for index, tag in ((2, "byte"), (5, "out:num")):
            wrong = deepcopy(self.h)
            wrong["helpers"]["ChangeAttack"]["signature"][index] = tag
            with self.assertRaises(ValueError):
                compile_current(item, body, hints, wrong)
        wrong = deepcopy(hints)
        next(s for s in wrong["steps"] if "to" in s)["to"] = 123456
        with self.assertRaises(ValueError):
            compile_current(item, body, wrong, self.h)
        wrong = deepcopy(hints)
        next(s for s in wrong["steps"] if s["bo"] == 432)["args"][2] = {"bool": True}
        with self.assertRaises(ValueError):
            compile_current(item, body, wrong, self.h)

    def test_matching_duplicate_predicates_require_exact_equivalence(self):
        item, body, hints = self.parts("unit_grumman_hellcat2")
        program, names, _ = compile_current(item, body, hints, self.h)
        self.assertEqual(names.equivalent_bodies, [[4, 5]])
        a, b = program["locals"].values()
        self.assertEqual(a, b)
        wrong = dict(body)
        wrong[5] = replace(body[5], compiled=body[5].compiled + 1)
        with self.assertRaises(ValueError):
            compile_current(item, wrong, hints, self.h)

    def test_object_field_reads_require_name_and_receiver(self):
        item, body, hints = self.parts("event_vanguard_ita")
        program, _, _ = compile_current(item, body, hints, self.h)
        statements = program["locals"]["alreadyHasTheAbility"]
        read, = (s for s in statements if s["bo"] == 247)
        arg = read["src"]["args"][0]
        self.assertEqual(arg["var"], "cardsGivingAbility")
        self.assertTrue(arg["ctx"]["var"])
        changed = deepcopy(hints)
        next(s for s in changed["locals"]["alreadyHasTheAbility"] if s["bo"] == 247)["src"]["args"][0].pop("ctx")
        with self.assertRaises(ValueError):
            compile_current(item, body, changed, self.h)

    def test_format_requires_all_writes_to_one_receiver(self):
        item, body, hints = self.parts("event_seize_the_initiative")
        # Old destinations are empty. They still cannot provide training labels.
        with self.assertRaises(ValueError):
            compile_current(item, body, hints, self.h, training=True)
        current, labels, _ = compile_current(item, body, hints, self.h)
        change, = labels.current_recovery
        self.assertEqual(change["kind"], "integer_format")
        argument, = change["arguments"]
        self.assertEqual(argument["key"], "level")
        self.assertEqual(len(argument["fields"]), 7)
        by_offset = {step["bo"]: step for step in current["steps"]}
        self.assertEqual(by_offset[argument["integer"]]["dst"], argument["slot"])
        self.assertEqual(by_offset[change["pc"]]["src"]["args"][1],
                         {"math": "Conv_IntToString", "args": [{"var": argument["slot"], "scope": "local"}]})
        # Keep all seven field names and types. Redirect one write away from the aggregate.
        wrong = deepcopy(body)
        graph = wrong[change["routine"]]
        pc = argument["integer"]
        op, (member, field, _), value = graph.steps[pc]
        graph.steps[pc] = (op, (member, field, value), value)
        with self.assertRaises(ValueError):
            compile_current(item, wrong, hints, self.h)
