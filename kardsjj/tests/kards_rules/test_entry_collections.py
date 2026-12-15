"""Structural array witnesses, isolated KLink cursors and real producer/consumer checks."""
from pathlib import Path
from types import SimpleNamespace
import json
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, entry_collections, helper_evidence, inventory, kernel_bridge, more_helpers
from kards_rules.entry_collections import elements, probe, project, structure


def field(typ, width, size, key=10, flags=0):
    return elements.HEADER.pack(typ, 0, key, 0, 1, 1, width, flags).ljust(size, b"\0")


def fragment():
    array, counter, index, size, test, item, step, pos = [("var", (i, 0)) for i in range(10, 18)]
    lib = ("object", -21)
    fn = SimpleNamespace(index=3, graph=True, inputs=(), outputs=(),
        types={node[1]: typ for node, typ in zip((array, counter, index, size, test, item, step, pos),
               ("list", "num", "num", "num", "bool", "num", "num", "num"))},
        steps={
            0: ("set", counter, ("const", 0)),
            1: ("set", index, ("const", 0)),
            2: ("set", size, ("on", lib, ("call", 28, -14, [array]))),
            3: ("set", test, ("call", 104, -16, [counter, size])),
            4: ("unless", 13, test),
            5: ("set", index, counter),
            6: ("push", 10),
            7: ("on", lib, ("call", 28, -13, [array, index, item])),
            8: ("set", pos, ("on", lib, ("call", 28, -12, [("member", 21), item]))),
            9: ("pop",),
            10: ("set", step, ("call", 104, -15, [counter, ("const", 1)])),
            11: ("set", counter, step),
            12: ("jump", 2),
            13: ("return", ("const", None)),
        })
    export = SimpleNamespace(fields={"members": [dict(index=21, suffix=0, scope="class", kind="list[num]")]})
    roles = {2: "Array_Length", 3: "Less_IntInt", 7: "Array_Get", 10: "Add_IntInt"}
    return fn, export, roles


def projected(append="unique", element=(4, 47)):
    fn, export, roles = fragment()
    cursor = structure.parse(export, fn, 2, roles)
    model = elements.fit({"a": [((4, 47), "Int")], "b": [((4, 47), "Int")]})
    opts = {(28 if pc in (2, 7) else 104, ref): dict(candidates=[roles[pc]], status="unique")
            for pc, ref in ((2, -14), (3, -16), (7, -13), (10, -15))}
    opts[28, -12] = dict(name="Array_Add", exact_support=4, status=append)
    return project.project(fn, cursor, {(3, (10, 0)): element}, model, opts)


class Structural(unittest.TestCase):
    def test_pair_identity_width_alignment_and_duplicate_keys(self):
        outer, inner = field(0, 16, 47), field(32, 4, 47)
        def parse(raw):
            return elements.local(raw, 0, SimpleNamespace(offset=len(raw), types={(10, 0): "list"}))
        self.assertEqual(parse(outer + inner), {(10, 0): (4, 47)})
        self.assertEqual(parse(outer + field(43, 8, 51)), {(10, 0): (8, 51)})
        for bad in (outer, outer + field(32, 4, 47, key=11), outer + field(32, 4, 47, flags=1),
                    outer + field(32, 4, 51), outer + field(0, 4, 47), (outer + inner) * 2, inner):
            self.assertEqual(parse(bad), {})

    def test_conflicting_shapes_and_single_card_evidence_are_not_accepted(self):
        shape = (4, 47)
        records = {"a": [(shape, "Int")] * 8}
        self.assertIsNone(elements.fit(records).resolve(shape))
        records["b"] = [(shape, "Int")]
        self.assertEqual(elements.fit(records).resolve(shape), "Int")
        records["c"] = [(shape, "Object")]
        self.assertIsNone(elements.fit(records).resolve(shape))

    def test_wrong_stride_wrong_library_and_ambiguous_appender(self):
        with self.assertRaisesRegex(ValueError, "unconfirmed_element"):
            projected(element=(8, 51))
        fn, export, roles = fragment()
        fn.steps[7] = ("on", ("object", -31), fn.steps[7][2])
        with self.assertRaisesRegex(ValueError, "array_read_mismatch"):
            structure.parse(export, fn, 2, roles)
        ambiguous = projected("ambiguous")
        self.assertEqual(ambiguous.body_issue, "ambiguous_append")
        self.assertNotIn(8, ambiguous.rows)
        self.assertIsNone(ambiguous.trial_program()[1]["output"])

    def test_cross_scope_alias_and_modified_induction(self):
        fn, export, roles = fragment()
        export.fields["members"][0]["scope"] = "inherited"
        self.assertIsNone(structure.parse(export, fn, 2, roles).append)
        fn.steps[12] = ("jump", 1)
        with self.assertRaisesRegex(ValueError, "wrong_induction"):
            structure.parse(export, fn, 2, roles)
        fn, export, roles = fragment()
        fn.steps[14] = ("set", fn.steps[0][1], ("const", 7))
        with self.assertRaisesRegex(ValueError, "unexplained_counter_access"):
            structure.parse(export, fn, 2, roles)

    def test_numeric_zero_is_distinct_from_false_and_order_is_preserved(self):
        p = projected()
        program, pins = p.trial_program()
        self.assertEqual(pins["output"], "__member_21_0")
        self.assertEqual(p.rows[8]["src"]["args"][0]["scope"], "instance")
        values = [9, 0, -2, 9]
        case = dict(items=values, stop=False)
        trace = probe._expected_steps(program, len(values))
        row = dict(programs_executed=1, warnings=0, unresolved_jumps=0, step_limit_hits=0, faulted_programs=0,
                   unsupported_instructions=0, unsupported_ops={}, unimplemented_calls={}, engine_gaps={},
                   input=values, reads=[dict(index=i, item=v) for i, v in enumerate(values)],
                   output=values, conditions=[True] * 4 + [False], steps=trace, steps_executed=len(trace))
        self.assertEqual(probe.assess(p, program, case, row, row)["output"], values)
        for edits in [dict(output=[9, -2, 0, 9]), dict(input=[9, False, -2, 9]),
                      dict(conditions=[True] * 4 + [0]), dict(reads=row["reads"][:3]), dict(steps=trace[:-1])]:
            changed = dict(row, **edits)
            with self.assertRaises(ValueError):
                probe.assess(p, program, case, changed, changed)
            with self.assertRaisesRegex(ValueError, "different_repeat"):
                probe.assess(p, program, case, row, changed)

    def test_reject_non_integer_seed(self):
        for bad in (-1, False, 2**64):
            with self.assertRaisesRegex(ValueError, "invalid_seed"):
                entry_collections.inspect_collections(seed=bad)


@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "Steam data and independent KLink required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD or
                kernel_bridge._sha(alignment.HOME / "BotData/card-ir.json") != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("fixture numbers are for the reviewed source pair")
        cls.report = entry_collections.inspect_collections(include_programs=True)
        cls.parts = [p for label in ("cards", "changed_cards") for card in cls.report[label].values()
                     for p in card["parts"]]

    def test_source_holdouts_are_instructions_not_whole_card_coverage(self):
        r = self.report
        held = r["validation"]
        self.assertEqual((held["training_cards"], held["selected_cards"], held["selected"], held["sites"],
                          held["wrong"]), (1617, 560, 724, 7426, 0))
        self.assertEqual((held["abstained"], held["detached"]), (85, 28))
        self.assertEqual(held["elements"], dict(Object=dict(matched=3182), Int=dict(matched=911),
                         Byte=dict(matched=21), Name=dict(unknown=14)))
        self.assertEqual(r["summary"]["arrays"]["kinds"], dict(Object=47, Int=26))
        self.assertEqual(held["body_combinations"], {"Object/append_card_id": 37, "Object/append_item": 5})
        self.assertFalse(r["active_cards"] or r["execution_verified"] or r["bindings_reusable"])
        json.dumps(r, allow_nan=False)

    def test_fresh_and_changed_groups_and_unresolved_consumers(self):
        new, changed = self.report["summary"], self.report["changed_summary"]
        self.assertEqual((new["cards"], new["fragments"], new["cases"]), (32, 46, 140))
        self.assertEqual((changed["cards"], changed["official_cards"], changed["fragments"],
                          changed["cases"]), (32, 21, 50, 151))
        self.assertEqual(new["bodies"], dict(append_card_id=3, append_item=2, unresolved=41))
        self.assertEqual(changed["bodies"], dict(unresolved=50))
        self.assertEqual(new["skipped"], dict(not_first_operation=1))
        self.assertEqual(changed["arrays"]["unknown"], 56)
        self.assertTrue(all(not p["whole_entry"] and not p["whole_card"] for p in self.parts))

    def test_every_cursor_observes_typed_values_empty_and_repeated_inputs(self):
        for p in self.parts:
            t = p["trial"]
            self.assertEqual(t["status"], "observed", t)
            self.assertTrue(t["repeatable"] and t["synthetic_input"] and t["synthetic_continuation"])
            self.assertEqual(len(p["operations"]), len(p["source_sites"]))
            empty, single, repeated, *stop = t["cases"]
            self.assertEqual(empty["visited"], [])
            self.assertEqual(len(single["visited"]), 1)
            self.assertEqual(repeated["visited"], repeated["items"])
            self.assertLess(len({json.dumps(v) for v in repeated["visited"]}), len(repeated["visited"]))
            self.assertEqual(bool(stop), p["break_guard"])
            if stop:
                self.assertTrue(stop[0]["items"] and stop[0]["stopped"])
                self.assertEqual(stop[0]["visited"], [])
            if p["body"] == "append_card_id":
                self.assertEqual(repeated["output"], [45, 42, 45, 43])
                self.assertEqual(p["same_body_and_type_holdouts"], 37)
            elif p["body"] == "append_item":
                self.assertEqual(repeated["output"], [9, 0, -2, 9])
                self.assertEqual(p["same_body_and_type_holdouts"], 0)
            else:
                self.assertIsNone(repeated["output"])

    def test_draw_slots_member_preservation_and_full_hand_controls(self):
        draws = sorted((p["draw"] for p in self.parts if "draw" in p), key=lambda v: v["count"])
        self.assertEqual([d["count"] for d in draws], [1, 2])
        self.assertEqual([d["closed_event"] for d in draws], ["OnAfterAttack", None])
        self.assertNotIn("program", draws[1])
        self.assertEqual(draws[0]["program"]["entrypoints"].keys(), {"OnAfterAttack"})
        for d in draws:
            t = d["trial"]
            self.assertEqual(t["status"], "observed", t)
            self.assertFalse(t["synthetic_input"] or d["full_combination_holdout"] or d["whole_card"]
                             or d["caller_trigger_verified"] or d["member_default_verified"])
            self.assertEqual(t["synthetic_continuation"], d["closed_event"] is None)
            self.assertEqual((d["output_index"], d["exact_call_support"]), (5, 180))
            normal, prior, full = t["cases"]
            ids = [81, 82][:d["count"]]
            self.assertEqual(normal["zones"]["hand"], ids)
            self.assertEqual(normal["output"], ids)
            self.assertEqual(prior["output"], [63, 63] + ids)
            self.assertEqual(full["zones"]["discard"], ids)
            self.assertEqual(full["output"], ids)
            self.assertEqual(full["zones"]["hand"], list(range(50, 60)))
            self.assertEqual(full["zones"]["other"], [91, 92, 93, 94])


if __name__ == "__main__":
    unittest.main(verbosity=2)
