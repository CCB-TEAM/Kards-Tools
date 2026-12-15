"""Regenerate isolated entry programs without replaying the old card IR."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, flow, helper_evidence, inventory, more_helpers, novel_candidates as novel


class Contracts(unittest.TestCase):
    def test_legacy_outputs_are_checked_by_position_and_slot(self):
        row = dict(op="call", fn="Lookup", args=[{"int": 1}, {"var": "dest"}],
                   outs=[dict(param=1, slot="dest")])
        refs = {"one": dict(steps=[row, row]), "two": dict(steps=[dict(row, outs=[])]),
                "three": dict(locals={"Helper": [dict(row, outs=[dict(param=1, slot="wrong")])]})}
        shared = {"Lookup": dict(routines=[43], signatures={"43": ["num", "out:bool"]})}
        report = novel.output_contracts(refs, shared)["Lookup"]
        self.assertEqual(report["status"], "conflict")
        self.assertEqual(report["conflict_cards"], ["three", "two"])
        self.assertEqual((report["expected"], report["cards"], report["calls"]), ([1], 3, 4))
        self.assertTrue(report["inconsistent"])
        self.assertEqual(novel.output_contracts({"one": refs["one"]}, shared)["Lookup"]["status"], "matched")
        self.assertEqual(novel.output_contracts({"one": refs["one"]}, {})["Lookup"]["status"], "unresolved")

    def test_custom_functions_never_join_the_global_dictionary(self):
        ref = {"locals": {"Private": []}, "entrypoints": {"Wrapped": 13},
               "steps": [dict(op="call", fn="Private"), dict(op="call", fn="Wrapped")]}
        self.assertEqual(novel.output_contracts({"one": ref}, {}), {})

    def test_nonoverlapping_lexical_ranges_exclude_anonymous_alternatives(self):
        local = {10: "intproperty", 15: "none"}
        shared = {3: "apply", 12: "draw", 32: "move", 33: "operate"}
        self.assertFalse(novel._overlap(local, 13, shared, 5))
        self.assertTrue(novel._overlap(local, 13, shared, 24))
        self.assertTrue(novel._overlap(local, 13, shared, 32))
        self.assertFalse(novel._overlap(local, 13, shared, 33))

    def test_closed_entry_transfer_includes_backward_jump_but_refuses_cycles(self):
        fn = SimpleNamespace(steps={0: ("push", 11), 2: ("dispatch",), 5: ("pop",),
                                    8: ("jump", 5), 11: ("return", ("const", None))}, graph=True)
        self.assertEqual([v["bo"] for v in novel._scope(fn, 8)], [8, 5, 11])
        fn.steps[5] = ("jump", 8)
        with self.assertRaises(ValueError):
            novel._scope(fn, 8)

    def test_only_closed_literal_outputs_can_be_evaluated(self):
        program = dict(locals={"lookup": [dict(op="set", dst="result", dst_scope="local", src={"int": 4}),
                                           dict(op="return")]}, local_outputs={"lookup": ["result"]})
        self.assertEqual(novel.evaluate_constant(program, "lookup"), {"result": 4})
        for bad in (dict(program, steps=[{"op": "call"}]), dict(program, local_outputs={"lookup": ["result", "gap"]})):
            with self.assertRaises(ValueError):
                novel.evaluate_constant(bad, "lookup")
        for bad in ({"int": True}, {"call": "Lookup"}, {"var": "x"}, {"int": 1, "bool": False}):
            candidate = deepcopy(program)
            candidate["locals"]["lookup"][0]["src"] = bad
            with self.assertRaises(ValueError):
                novel.evaluate_constant(candidate, "lookup")


@unittest.skipUnless(inventory.STEAM.is_file() and (alignment.HOME / "BotData/card-ir.json").is_file(),
                     "local reviewed client and KLink symbols required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD
                or alignment.load_index()[1] != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("only the reviewed source pair has a fixture")
        cls.report = novel.inspect_candidates(include_programs=True)

    def test_whole_card_holdout_compares_actual_reconstructed_programs(self):
        stats = self.report["validation"]
        self.assertGreaterEqual(stats["cards"], 1600)
        self.assertGreaterEqual(stats["tested"], 3300)
        self.assertGreaterEqual(stats["selected"], 120)
        self.assertEqual(stats["agreed"], stats["selected"])
        self.assertEqual((stats["wrong"], stats["errors"]), (0, []))

    def test_unseen_cards_have_no_reference_or_entire_card_claim(self):
        samples, _ = alignment.load_index()
        report = self.report
        self.assertFalse(set(report["cards"]) & set(samples))
        self.assertFalse(report["bindings_reusable"] or report["execution_verified"] or report["active_cards"])
        stats = report["summary"]
        self.assertEqual((stats["cards"], stats["methods"]), (95, 259))
        self.assertEqual((stats["entries"], stats["needs_external_inputs"], stats["constant_evaluated"]), (9, 3, 2))
        self.assertEqual(sum(stats["blocked"].values()) + stats["entries"], stats["methods"])
        self.assertFalse(any(row["whole_card"] or row["execution_verified"] for row in report["cards"].values()))
        json.dumps(report, ensure_ascii=False, allow_nan=False)

    def test_each_program_contains_one_closed_entry_and_no_unknown_target_fallback(self):
        counts = Counter()
        for card in self.report["cards"].values():
            for row in card["entries"]:
                program, name = row["program"], row["name"]
                digest = hashlib.sha256(json.dumps(program, sort_keys=True, ensure_ascii=False,
                                                   separators=(",", ":")).encode()).hexdigest()
                self.assertEqual(digest, row["projected_sha256"])
                self.assertEqual(row["grade"], "yellow")
                self.assertEqual(flow.scope(program, name)["included"], [name])
                self.assertEqual(set(program["entrypoints"]) | set(program["locals"]), {name})
                self.assertEqual(row["statements"], len(row["assignment_order"]))
                if row["external_inputs"]:
                    self.assertEqual(row["external_inputs"], [1])
                    self.assertEqual(row["inputs"][1], "__input_1")
                if "constant_result" in row:
                    self.assertEqual(novel.evaluate_constant(program, name), {"damage": 2})
                counts.update(op["name"] for op in row["effects"])
        self.assertEqual(counts, dict(MakeCardsFight=2, CustomAbilityAdd=3, selectCardToDraw=2,
                                      GetLocationCardBySide=2, DamageCard=2))

    def test_inconsistent_old_output_slots_remain_quarantined(self):
        differences = self.report["output_differences"]
        self.assertEqual({name for name, row in differences.items() if row["status"] == "conflict"},
                         {"DrawCardsFromDeckBySide", "ForceCardChangeLocation", "SpawnCardInDeckBySide",
                          "SpawnCardInHandBySide", "SpawnCardOnBattlefield"})
        draw = differences["DrawCardsFromDeckBySide"]
        self.assertEqual(draw["expected"], [5])
        self.assertEqual([(x["slots"], x["calls"]) for x in draw["observed"]], [([], 164), ([5], 73)])
        self.assertEqual(differences["getHasGameplayTag"]["status"], "unresolved")
        self.assertIn("output_contract:DrawCardsFromDeckBySide", self.report["summary"]["blocked"])
        for row in self.report["cards"].values():
            for entry in row["entries"]:
                self.assertFalse({effect["name"] for effect in entry["effects"]} & set(differences))


if __name__ == "__main__":
    unittest.main(verbosity=2)
