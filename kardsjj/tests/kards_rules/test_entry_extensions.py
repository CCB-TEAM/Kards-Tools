"""Checks for versioned literal proposals, anonymous callbacks and isolated runs."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, entry_extensions, helper_evidence, inventory, kernel_bridge, more_helpers
from kards_rules.entry_extensions import literals, recovery, trials
from kards_rules.selection_scenes import fixed_pool


class Names(unittest.TestCase):
    def test_decimal_suffix_and_leading_zero(self):
        self.assertEqual(literals.split_name("card_event_alpha_175"), ("card_event_alpha", 176))
        self.assertEqual(literals.split_name("card_unit_alpha_0"), ("card_unit_alpha", 1))
        self.assertEqual(literals.split_name("card_unit_alpha_01"), ("card_unit_alpha_01", 0))
        with self.assertRaisesRegex(ValueError, "name_spelling"):
            literals.split_name("card_unit_alpha;card_unit_beta")

    def test_rank_does_not_use_the_order_of_the_related_list(self):
        refs = ("card_unit_z", "card_event_a_7")
        expected = {("name", 9, 0): refs[0], ("name", 7, 8): refs[1]}
        for names in (refs, tuple(reversed(refs))):
            result = literals.propose("card_unit_m", (8, 0), names, {10: "cardfunction"}, set(expected))
            self.assertEqual(result.mapping, expected)
            self.assertEqual(result.related, names)

    def test_rank_requires_matching_self_all_explicit_slots_and_no_collisions(self):
        refs = ["card_unit_z"]
        anchors, names = {10: "cardfunction"}, {("name", 9, 0)}
        for own, actual, hints, uses in [
                ((8, 1), refs, anchors, names), ((7, 0), refs, anchors, names),
                ((8, 0), refs * 2, anchors, names), ((8, 0), refs, anchors, set()),
                ((8, 0), refs, dict(anchors) | {9: "cardid"}, names),
                ((8, 0), refs, anchors, names | {("name", 6, 0)}),
                ((8, 0), refs, {}, names), ((8, 0), ["card_unit_m"], anchors, names)]:
            with self.assertRaises(ValueError):
                literals.propose("card_unit_m", own, actual, hints, uses)

    def test_direct_contract_requires_actual_math_import_and_object_destination(self):
        from types import SimpleNamespace
        fn = SimpleNamespace(types={(4, 0): "object"})
        dest = ("var", (4, 0))
        self.assertTrue(recovery._lookup(fn, ("set", dest, ("call", 104, -11, [("name", 11, 0)]))))
        for call in (("call", 69, -11, [("name", 11, 0)]), ("call", 104, -11, [("const", 1)]),
                     ("call", 104, 11, [("name", 11, 0)]), ("call", 104, -11, [])):
            self.assertFalse(recovery._lookup(fn, ("set", dest, call)))

    def test_nonrepeatable_trials_are_blocked(self):
        stream = iter([{"id": 1}, {"id": 2}])
        with self.assertRaisesRegex(ValueError, "not_repeatable"):
            trials._repeat(lambda: next(stream))


@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "local Steam and independent KLink are required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD or
                kernel_bridge._sha(alignment.HOME / "BotData/card-ir.json") != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("fixture numbers are for the reviewed source pair")
        cls.report = entry_extensions.inspect_extensions(include_programs=True)
        cls.entries = [row for card in cls.report["cards"].values() for row in card["entries"].values()]

    def test_raw_rank_counterexamples_are_never_enabled(self):
        data = self.report["rank_diagnostics"]
        self.assertFalse(data["rank_alone_accepted"])
        errors = {x["id"] for x in data["differences"]}
        self.assertEqual(errors, {"card_unit_119_grenadier", "card_unit_3rd_carpathian"})
        self.assertFalse(errors.intersection(self.report["cards"]))
        self.assertEqual(self.report["active_cards"], 0)
        self.assertFalse(self.report["execution_verified"] or self.report["bindings_reusable"])

    def test_whole_card_holdout_separates_identical_and_corrected_output_annotations(self):
        held = self.report["validation"]
        self.assertEqual((held["folds"], held["selected_cards"], held["wrong"]), (5, 28, 0))
        self.assertEqual(sum(g.get("identical", 0) for g in held["groups"].values()), 15)
        self.assertEqual(sum(g.get("output_annotation", 0) for g in held["groups"].values()), 13)
        self.assertEqual(held["groups"][recovery.SELECTOR]["identical"], 5)
        self.assertEqual(self.report["lookup_evidence"], dict(cards=8, calls=23))
        self.assertEqual(self.report["declarations"]["SpawnCardOnBattlefield"], [10])
        self.assertEqual(self.report["declarations"]["DrawCardsFromDeckBySide"], [5])

    def test_selector_uses_assignment_order_and_reaches_every_answer(self):
        selectors = [e for e in self.entries if e["name"] == recovery.SELECTOR]
        self.assertEqual(len(selectors), 2)
        for candidate in selectors:
            trial = candidate["trial"]
            self.assertEqual(trial["status"], "observed", trial)
            self.assertEqual(trial["scope"], "offered_and_received")
            self.assertTrue(trial["repeatable"])
            self.assertFalse(trial["whole_card"] or trial["dependency_effects_verified"])
            self.assertEqual([x["index"] for x in trial["paths"]], [0, 1, 2])
            self.assertEqual([x["selected"] for x in trial["paths"]], candidate["destinations"])
            self.assertEqual(tuple(candidate["destinations"]), fixed_pool(candidate["program"]))
            self.assertTrue(all(x["created_id"] == 1001 for x in trial["paths"]))
            self.assertEqual(len({x["state_digest"] for x in trial["paths"]}), 3)
            program = deepcopy(candidate["program"])
            copy = next(s for s in program["locals"][recovery.SELECTOR] if s["op"] == "setArray")
            copy["values"].reverse()
            self.assertNotEqual(fixed_pool(program), tuple(candidate["destinations"]))
        self.assertEqual(sorted(x["trial"]["damage_adapter_compared"] for x in selectors), [False, True])

    def test_actual_draw_and_spawn_traces_keep_unknown_defaults(self):
        summary = self.report["summary"]
        self.assertEqual(summary["trial_status"], {"observed": 5})
        self.assertEqual((summary["movement_draws"], summary["spawned"], summary["choice_paths"]), (1, 3, 6))
        moves = [e["trial"] for e in self.entries if e["name"] == "OnMoveToFrontline"]
        self.assertEqual(len(moves), 1)
        self.assertEqual((moves[0]["dispatch_count"], moves[0]["drawn_id"]), (1, 4))
        self.assertFalse(moves[0]["list_contents_verified"])
        for entry in self.entries:
            if entry["name"] != "OnPlayedFromHand":
                continue
            trial = entry["trial"]
            self.assertTrue(entry["uninitialized_temporaries"])
            self.assertFalse(trial["default_value_verified"])
            self.assertEqual(trial["text_control_agreement"], [True, True])
            self.assertTrue(all(v["flag"] is True and v["method"] == 6 for v in trial["objects"]))
            self.assertEqual(sorted(v["name"] for v in trial["objects"]), entry["destinations"])
            self.assertTrue(all("[" in write for write in trial["original_slot_writes"]))
        json.dumps(self.report, allow_nan=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
