"""Checks on property evidence, ambiguous choices, isolated effects and repeated offline runs."""
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import (alignment, collection_sources, helper_evidence, inventory, kernel_bridge,
                         more_helpers, symbol_evidence)
from kards_rules.collection_sources import contracts, lower, probe, resolve
from kards_rules.entry_collections import elements


def field(typ, width, size, key=10, flags=0):
    return elements.HEADER.pack(typ, 0, key, 0, 1, 1, width, flags).ljust(size, b"\0")


def pair_fixture():
    return [dict(name=name, trial=dict(status="observed", cases=[
        dict(layout="reversed", mirror=False, before_sha256="a", after_sha256="b",
             source=[dict(card=v) for v in ids], query_only=False)
    ]), counterfactual=dict(status="observed", cases=[
        dict(layout="opposing_front", mirror=False, before_sha256="x", after_sha256="x",
             source=[dict(card=v) for v in counter], query_only=True)
    ])) for name, ids, counter in ((contracts.SUPPORT, [41, 43, 42], [41, 42]),
                                     (contracts.BOARD, [41, 42, 43], [41, 42, 43]))]


class Structure(unittest.TestCase):
    def test_typed_declarations_need_unique_nested_property(self):
        outer, inner = field(0, 16, 47), field(20, 4, 47)
        def parse(raw):
            fn = SimpleNamespace(offset=len(raw), types={(10, 0): "list"})
            return resolve._shape_fields(raw, 0, fn)
        self.assertEqual(parse(outer + inner), {(10, 0): (4, 47)})
        self.assertEqual(parse(outer + field(21, 8, 51)), {(10, 0): (8, 51)})
        for bad in (outer, inner, outer + field(20, 4, 47, 11), outer + field(20, 4, 47, flags=1),
                    outer + inner + inner, outer + field(0, 4, 47), outer + outer + inner):
            self.assertFalse(parse(bad))

    def test_shape_filters_compare_owner_and_suffix_and_declared_class_fields(self):
        shape = (("object", False, 1), ("list", True, 2))
        site = SimpleNamespace(owner=4, pins=[symbol_evidence._Pin("?", "member", 20),
                                             symbol_evidence._Pin("list", "var", 10, 3)])
        local = {(4, (10, 3)): (8, 51), (4, (10, 0)): (4, 47), (5, (10, 3)): (4, 47)}
        shared = {(111, 1): (8, 51), (195, 1): (4, 47)}
        self.assertTrue(resolve._typed(site, shape, 111, shared, local, {(20, 0): "object"}))
        self.assertFalse(resolve._typed(site, shape, 195, shared, local, {(20, 0): "object"}))
        self.assertFalse(resolve._typed(site, shape, 111, shared, local, {(20, 0): "byte"}))
        self.assertTrue(resolve._typed(site, shape, 195, shared, {}, {(20, 2): "byte"}))

    def test_unique_writer_refuses_multiple_candidates_and_aliased_output(self):
        key, array = (69, 34), ("var", (14, 2))
        def writer(args):
            return ("on", ("member", 21), ("call", *key, args))
        steps = {50: writer([array])}
        export = SimpleNamespace(routines={3: SimpleNamespace(steps=steps)})
        cursor = SimpleNamespace(owner=3, array=array)
        model = SimpleNamespace(library={1: [("list", True, 12)]}, declarations={key: [1]})
        self.assertEqual(resolve.writers(export, cursor, model), [(50, key, 0)])
        steps[60] = writer([array])
        with self.assertRaisesRegex(ValueError, "no_unique_writer"):
            resolve.source(export, SimpleNamespace(cursor=cursor), model)
        steps[60] = writer([array, array])
        self.assertFalse(resolve.writers(export, cursor, model))
        model.library[1][0] = ("list", False, 12)
        del steps[60]
        self.assertFalse(resolve.writers(export, cursor, model))

    def test_conflicts_and_single_training_card_do_not_resolve(self):
        key = (69, 26)
        v = SimpleNamespace(model=SimpleNamespace(name="A"), exact=1)
        obj = resolve.Symbols({}, {}, {key: [v]}, {}, {key: [45]}, {"A": [45]}, {}, set())
        self.assertFalse(obj.unique(key, "A"))
        v.exact = 2
        self.assertTrue(obj.unique(key, "A"))
        obj.conflict.add(key)
        self.assertFalse(obj.unique(key, "A"))
        self.assertEqual(obj.slots(key, "A"), [45])
        with self.assertRaisesRegex(ValueError, "unsupported_switch"):
            lower._constant_false(("const", 0))

    def test_distinguish_order_and_target_set_without_picking_a_winner(self):
        pair = pair_fixture()
        comparison = probe.compare(pair)
        self.assertIsNone(comparison["winner"])
        event, query = comparison["cases"]
        self.assertTrue(event["same_targets"] and event["same_board"])
        self.assertFalse(event["same_order"] or query["same_targets"])
        pair[0]["counterfactual"]["cases"][0]["before_sha256"] = "z"
        with self.assertRaisesRegex(ValueError, "different_starting_board"):
            probe.compare(pair)
        with self.assertRaisesRegex(ValueError, "incomplete_comparison"):
            probe.compare(pair[:1])
        pair[1]["trial"]["status"] = "unconfirmed"
        self.assertEqual(probe.compare(pair)["status"], "unconfirmed")

    def test_counterfactual_is_restricted_to_a_pure_query(self):
        program = dict(steps=[dict(op="call", bo=i, fn=n) for i, n in enumerate(
            ("Array_Clear", contracts.OPPOSITE, contracts.SUPPORT, contracts.MULTIPLE))])
        proposal = lower.Plan("paired_event", contracts.SUPPORT, "fixture", {}, program,
                              dict(output="member", result="output"), [1, 2, 3])
        query = probe._query_only(proposal)
        self.assertIsNone(query.pins["result"])
        self.assertIsNone(query.pins["output"])
        self.assertEqual([step.get("fn") for step in query.program["steps"]],
                         [contracts.OPPOSITE, contracts.SUPPORT, None])
        self.assertEqual(len(proposal.program["steps"]), 4)
        proposal.program["steps"].reverse()
        with self.assertRaisesRegex(ValueError, "unsafe_counterfactual"):
            probe._query_only(proposal)

    def test_invalid_seed_fails_before_disk_access(self):
        for bad in (-1, True, 2**64):
            with self.assertRaisesRegex(ValueError, "invalid_seed"):
                collection_sources.inspect_sources(seed=bad)


@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "Steam data and independent KLink required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD or
                kernel_bridge._sha(alignment.HOME / "BotData/card-ir.json") != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("different client/reference pair")
        cls.report = collection_sources.inspect_sources(include_programs=True)

    def test_heldout_name_and_direct_operation_results_are_separate(self):
        val = self.report["validation"]
        self.assertEqual(val["folds"], 5)
        self.assertGreaterEqual(val["evaluated_cards"], 540)
        self.assertEqual(val["errors"], [])
        self.assertGreaterEqual(val["sources"]["considered"], 665)
        self.assertGreaterEqual(val["sources"]["typed_slots_narrowed"], 190)
        self.assertGreaterEqual(val["sources"]["sole_typed_matched"], 44)
        self.assertGreaterEqual(val["sources"]["matched"], 159)
        self.assertGreaterEqual(val["operations"][contracts.NEIGHBORS]["matched"], 15)
        self.assertGreaterEqual(val["operations"]["GetCardFromID"]["matched"], 5)
        self.assertFalse(self.report["declarations"]["same_side_semantics_verified"])
        self.assertEqual(self.report["active_cards"], 0)
        self.assertFalse(self.report["normal_play_verified"] or self.report["bindings_reusable"])
        json.dumps(self.report, allow_nan=False)

    def test_real_adjacent_object_and_integer_lookup_probes(self):
        fresh = self.report["cards"]
        sources = fresh["card_event_battleship_row"]["sources"]
        adjacent = [d for d in sources if d["name"] == contracts.NEIGHBORS]
        self.assertEqual(len(adjacent), 2)
        self.assertTrue(any(d["status"] == "ambiguous" and "segment" not in d for d in sources))
        self.assertTrue(all(d["sole_typed_routine"] and len(d["base"]) == 3 for d in adjacent))
        pinned = next(d["segment"] for d in adjacent if d["segment"]["mode"] == contracts.PIN)
        rows = {c["layout"]: c for c in pinned["trial"]["cases"]}
        self.assertEqual(rows["beside_hq"]["pinned"], [43])
        self.assertEqual(rows["between"]["pinned"], [43, 44])
        self.assertEqual(rows["isolated"]["pinned"], [])
        state = next(d for d in fresh["card_unit_usaaf_spitfire_v"]["sources"] if d["name"] == contracts.READ)
        lookups = {c["layout"]: c for c in state["segment"]["trial"]["cases"]}
        self.assertIs(lookups["missing"]["found"], False)
        self.assertIs(lookups["blank"]["found"], True)
        self.assertEqual(lookups["duplicates"]["resolved"], [{"card": 43}, {"card": 42}, {"card": 43}])
        self.assertEqual(lookups["duplicates"]["visited"], [43, 42, 43])
        changed = self.report["changed_cards"]["card_event_exhaust_all_options"]["sources"]
        self.assertTrue(any(d["name"] == contracts.NEIGHBORS and d["sole_typed_routine"] for d in changed))
        pending = next(d for d in self.report["changed_cards"]["card_unit_panzer_iii_f"]["sources"]
                       if d["name"] == contracts.READ)
        self.assertEqual(pending["non_writer_candidates"], ["JSON_SetIntArray"])
        self.assertEqual(pending["status"], "single_name")
        self.assertNotIn("segment", pending)

    def test_paired_comparison_only_query_differs_and_event_trigger_is_not_assumed(self):
        d, = self.report["cards"]["card_unit_croatian_legion"]["sources"]
        self.assertEqual(d["typed_declarations"], [123, 124])
        self.assertIsNone(d["name"])
        self.assertEqual(d["status"], "ambiguous")
        self.assertIsNone(d["comparison"]["winner"])
        left, right = d["alternatives"]
        differences = [(a, b) for a, b in zip(left["candidate_event"]["steps"],
                       right["candidate_event"]["steps"], strict=True) if a != b]
        ((a, b),) = differences
        self.assertEqual((a["fn"], b["fn"]), contracts.SIDE)
        self.assertEqual(dict(a, fn=b["fn"]), b)
        for alternative in (left, right):
            self.assertEqual(alternative["closed_path"], "OnMoveToFrontline")
            self.assertFalse(alternative["execution_verified"] or alternative["trigger_verified"])
            self.assertTrue(alternative["trial"]["repeatable"])
            self.assertTrue(all(c["query_only"] and c["before_sha256"] == c["after_sha256"]
                                for c in alternative["counterfactual"]["cases"]))
            for row in alternative["trial"]["cases"]:
                self.assertNotIn(31, row["output"])
                self.assertEqual(row["result"], [42] if row["layout"] == "lethal" else [])
                self.assertEqual(row["hq"], [20, 19])
        self.assertEqual(self.report["summary"]["different_orders"], 2)
        self.assertEqual(self.report["summary"]["different_targets"], 2)

    def test_batch_covers_both_sides_without_running_live(self):
        for prefix, count, cases in (("summary", 8, 44), ("changed_summary", 12, 50)):
            row = self.report[prefix]
            self.assertGreaterEqual(row["segments"], count)
            self.assertEqual(row["trial_status"], {"observed": row["segments"]})
            self.assertGreaterEqual(row["cases"], cases)
        self.assertGreaterEqual(self.report["summary"]["paired_cases"], 16)
        self.assertGreaterEqual(self.report["summary"]["counterfactual_queries"], 4)


if __name__ == "__main__":
    unittest.main()
