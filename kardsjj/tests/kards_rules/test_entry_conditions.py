"""Control-flow, type, whole-card holdout and private KLink regression checks."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, entry_conditions, helper_evidence, inventory, kernel_bridge, more_helpers
from kards_rules.entry_conditions import evidence, graph, scenes


FLAG = ("var", (1, 0))
LAST = ("return", ("const", None))


def counter(limit=1, increment=1):
    i, temp = ("var", (2, 0)), ("var", (3, 0))
    return SimpleNamespace(graph=True, types={FLAG[1]: "bool", i[1]: "num", temp[1]: "num"}, steps={
        0: ("set", i, ("const", 0)),
        1: ("set", FLAG, ("call", 0x68, -1, [i, ("const", limit)])),
        2: ("unless", 7, FLAG),
        3: ("jump", 4),
        4: ("set", temp, ("call", 0x68, -2, [i, ("const", increment)])),
        5: ("set", i, temp),
        6: ("jump", 1),
        7: LAST,
    })


class Guards(unittest.TestCase):
    def test_scoped_return_and_actual_path(self):
        fn = SimpleNamespace(graph=True, steps={0: ("push", 40), 10: ("push", 30),
                             20: ("pop_unless", FLAG), 25: ("pop",), 30: ("pop",), 40: LAST})
        flow = graph.Graph(fn, 10)
        self.assertEqual(flow.trace([10, 20, 25, 30, 40]), [(20, True)])
        self.assertEqual(flow.trace([10, 20, 30, 40]), [(20, False)])
        for pcs in ([10, 20], [10, 20, 40], [10, 20, 30, 40, 40], []):
            with self.assertRaises(ValueError):
                flow.trace(pcs)

    def test_stack_underflow_unknown_destination_and_unbounded_cycle(self):
        for steps in ({0: ("pop",)}, {0: ("pop_unless", FLAG), 1: LAST},
                      {0: ("jump", 4), 1: LAST}, {0: ("unless", 0, FLAG), 1: LAST},
                      {0: ("push", 18), 1: ("jump", 0)}):
            with self.assertRaises(ValueError):
                graph.Graph(SimpleNamespace(graph=True, steps=steps), 0)

    def test_literal_integer_bounds_and_increment_only(self):
        flow = graph.Graph(counter(), 0)
        self.assertEqual((flow.loops[0].lower, flow.loops[0].upper), (0, 1))
        self.assertEqual(flow.trace([0] + [1, 2, 3, 4, 5, 6] * 2 + [1, 2, 7]),
                         [(2, True), (2, True), (2, False)])
        for limit, step in ((13, 1), (-1, 1), (True, 1), (2, 0), (2, True), (2, 2)):
            with self.assertRaisesRegex(ValueError, "unsupported_cycle"):
                graph.Graph(counter(limit, step), 0)

    def test_plausible_increments_do_not_hide_reentry_or_type_errors(self):
        fn = counter()
        fn.steps[2] = ("unless", 8, FLAG)
        fn.steps[8] = ("unless", 7, FLAG)
        fn.steps[9] = ("jump", 4)
        with self.assertRaisesRegex(ValueError, "counter_overflow"):
            graph.Graph(fn, 0)
        fn.steps[9] = ("jump", 5)
        with self.assertRaisesRegex(ValueError, "skipped_increment"):
            graph.Graph(fn, 0)
        fn = counter()
        fn.types[FLAG[1]] = "num"
        with self.assertRaisesRegex(ValueError, "unsupported_cycle"):
            graph.Graph(fn, 0)

    def test_definite_assignment_on_both_incoming_paths(self):
        fn = SimpleNamespace(graph=True, steps={0: ("unless", 2, FLAG), 1: ("jump", 2), 2: LAST})
        flow = graph.Graph(fn, 0)
        pin = dict(var="v", scope="local")
        rows = {0: {}, 1: dict(args=[pin], outs=[dict(param=0, slot="v")]),
                2: dict(src=dict(math="IsValid", args=[pin]))}
        with self.assertRaisesRegex(ValueError, "partial_assignment"):
            flow.verify_assignments(rows, set())
        with self.assertRaisesRegex(ValueError, "input_alias"):
            flow.verify_assignments(rows, {"v"})
        rows[0], rows[1] = rows[1], {}
        flow.verify_assignments(rows, set())
        rows[0] = dict(dst="v", dst_scope="instance")
        with self.assertRaisesRegex(ValueError, "member_write"):
            flow.verify_assignments(rows, set())

    def test_disjoint_votes_require_unanimity_and_distinct_cards(self):
        rows = {"a": [("choice", "eq")] * 99}
        self.assertEqual(evidence.operators(rows).support("choice", "eq"), 1)
        rows["b"] = [("choice", "eq")]
        evidence.operators(rows).check("choice", "eq")
        rows["c"] = [("choice", "ne")]
        with self.assertRaisesRegex(ValueError, "insufficient_choice"):
            evidence.operators(rows).check("choice", "eq")

    def test_unknown_condition_is_not_a_boolean(self):
        fn = SimpleNamespace(graph=True, steps={0: ("unless", 2, FLAG), 1: LAST, 2: LAST})
        flow = graph.Graph(fn, 0)
        row = dict(pcs=[0, 2], conditions=[dict(pc=0, value=False)], nested=[], warnings=[],
                   steps_executed=2, unresolved_jumps=0, step_limit_hits=0, faulted_programs=0,
                   unsupported_instructions=0, unsupported_ops={}, unimplemented_calls={})
        self.assertEqual(scenes._verify_trace(flow, dict(mode="both"), row, row)[1], [(0, False)])
        with self.assertRaisesRegex(ValueError, "not_repeatable"):
            scenes._verify_trace(flow, dict(mode="both"), row, dict(row, steps_executed=0))
        for invalid in (None, 0, True, "False"):
            row["conditions"][0]["value"] = invalid
            with self.assertRaisesRegex(ValueError, "non_boolean_branch"):
                scenes._verify_trace(flow, dict(mode="both"), row, row)

    def test_reject_untrusted_inputs_before_loading_client_or_kernel(self):
        for seed in (-1, 2**64, True, "1"):
            with self.assertRaisesRegex(ValueError, "invalid_seed"):
                entry_conditions.inspect_conditions(seed=seed)


@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "Steam data and independent KLink required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD or
                kernel_bridge._sha(alignment.HOME / "BotData/card-ir.json") != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("fixture numbers are for the reviewed source pair")
        cls.report = entry_conditions.inspect_conditions(include_programs=True)
        cls.entries = [r for card in cls.report["cards"].values() for r in card["entries"].values()]

    def group(self, name):
        return [e for e in self.entries if e["family"] == name]

    def test_agreement_and_failed_external_binding_are_preserved(self):
        data = self.report["validation"]
        self.assertEqual((data["folds"], data["training_cards"], data["entries"], data["wrong"]),
                         (5, 1617, 26, 1))
        self.assertEqual([x["issue"] for x in data["errors"]], ["external_input_name"])
        self.assertEqual(sum(g.get("identical", 0) for g in data["groups"].values()), 18)
        self.assertEqual(sum(g.get("output_annotation", 0) for g in data["groups"].values()), 7)
        self.assertEqual(data["components"], {k: dict(agreed=v) for k, v in
                         (("choice", 136), ("loop", 39), ("location", 17), ("hand_text", 140))})
        self.assertFalse(self.group("other"))
        self.assertEqual(self.report["summary"]["holdout_support"],
                         dict(family=3, single=1, no_whole_entry=5))

    def test_isolation_and_repeatability(self):
        summary = self.report["summary"]
        self.assertEqual((summary["input_cards"], summary["cards"], summary["observed_entries"],
                          summary["direct_cases"], summary["legacy_controls"]), (95, 9, 9, 18, 4))
        self.assertEqual(self.report["changed_summary"]["entries"], 0)
        self.assertEqual((summary["branches"], summary["tested_edges"], summary["edges"]), (8, 15, 16))
        self.assertFalse(self.report["active_cards"] or self.report["execution_verified"]
                         or self.report["bindings_reusable"])
        for entry in self.entries:
            trial = entry["trial"]
            self.assertEqual(entry["grade"], "yellow")
            self.assertTrue(trial["repeatable"] and trial["direct_entry_only"])
            self.assertFalse(trial["whole_card"] or trial["play_legality_verified"]
                             or trial["dependency_effects_verified"] or trial["default_value_verified"])
        json.dumps(self.report, allow_nan=False)

    def test_two_explicit_targets_and_the_original_null_output(self):
        entry, = self.group("damage_branch")
        self.assertEqual(entry["external_inputs"], [1])
        trial = entry["trial"]
        self.assertEqual([len(t["created"]) for t in trial["tests"]], [0, 1, 1, 2])
        self.assertEqual([t["targets_after"] for t in trial["tests"]], [[1, 1], [1, 0], [0, 1], [0, 0]])
        for test, old in zip(trial["tests"], trial["legacy_controls"], strict=True):
            self.assertEqual(test["targets"], [42, 43])
            self.assertEqual(test["targets_after"], old["targets_after"])
            self.assertTrue(all(v["owner"] == 2 and v["zone"] == 6 for v in test["created"]))
            self.assertTrue(all(x["value"] is None for x in old["conditions"]))
            self.assertFalse(old["created"])
        modified = deepcopy(entry["program"])
        next(r for r in modified["steps"] if r.get("fn") == "DamageCard")["args"][0]["var"] = "__input_1"
        with self.assertRaisesRegex(ValueError, "target_order"):
            list(scenes.controls(entry, modified, {}))

    def test_local_damage_and_null_control(self):
        self.assertEqual(self.report["multi_declaration"], dict(wrapper=52, delegated=17, input_order=[0, 2, 1],
                         shared_amount_with=51, output_pc=157))
        entry, = self.group("valid_object")
        real, empty = entry["trial"]["tests"]
        self.assertEqual((real["local_steps"], real["hq_after"], real["targets_after"]), (2, [18, 20], [2]))
        self.assertEqual((empty["local_steps"], empty["hq_after"], empty["targets_after"]), (0, [20, 20], [4]))

    def test_real_choice_edges_and_unused_mismatched_result(self):
        entry, = self.group("choice_counter")
        first, second = entry["trial"]["tests"]
        self.assertEqual([v["zone"] for v in first["created"]], [5])
        self.assertEqual([v["zone"] for v in second["created"]], [3, 3])
        self.assertEqual([first["hq_after"][0], second["hq_after"][0]], [16, 20])
        self.assertIn("unused_object_for_numeric_id", second["caveats"])
        self.assertEqual(entry["trial"]["missing_edges"], [dict(pc=354, value=True)])
        for targets in ([False], [True, False], [False] * 3):
            with self.assertRaisesRegex(ValueError, "unknown_choice_count"):
                list(scenes.controls(entry, entry["program"], dict(choice_targets=targets)))

    def test_counter_flow_and_position_mismatch(self):
        modes = {}
        for entry in self.group("bounded_counter"):
            case, = entry["trial"]["tests"]
            self.assertEqual([v["value"] for v in case["conditions"]], [True, True, False])
            modes[entry["name"]] = [case["source_zone"], *(v["zone"] for v in case["created"])]
        self.assertEqual(modes, {"OnPlayedFromHand": [8, 5, 5], "OnMoveToFrontline": [3, 7, 7]})
        deltas = []
        for entry in self.group("position_arithmetic"):
            positions = [x["positions"][0] for x in entry["trial"]["tests"]]
            self.assertEqual([v["requested"] for v in positions], [1, 2])
            self.assertEqual(positions[1]["final"] - positions[0]["final"], 1)
            for p in positions:
                self.assertEqual(p["after_move"], p["final"])
                self.assertEqual(p["occupied_by"], [31] if p["requested"] != p["after_move"] else [])
            deltas.append(positions[0]["final"] - positions[0]["requested"])
        self.assertEqual(sorted(deltas), [0, 0, 0, 1])
        self.assertEqual(self.report["summary"]["caveats"]["requested_position_differs_from_final"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
