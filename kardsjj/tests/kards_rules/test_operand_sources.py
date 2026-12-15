"""Variable-origin constraints, held-out evidence and isolated KLink comparisons."""
import json
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, helper_evidence, inventory, kernel_bridge, more_helpers, operand_sources
from kards_rules.operand_sources import checks, evidence, project


def usage(index):
    return evidence.Use((104, -5), 3, 28, "implicit", (("var", "num"), ("var", "num"), ("var", "bool")),
                        2, (index, 0), True)


class Structural(unittest.TestCase):
    def test_return_aliases_are_disjunctions_and_unknowns_do_not_exclude(self):
        opt = SimpleNamespace(model=SimpleNamespace(kinds={}))
        p = evidence.Profile()
        self.assertEqual(evidence._reject(opt, usage(7), p, {}), "missing_output")
        p.outputs.add((2,))
        p.aliases.update({"callfunc_notequal_intint_returnvalue", "k2node_switchinteger_cmpsuccess"})
        order = {8: "callfunc_getlocationcardbyside_card", 11: "callfunc_not_prebool_returnvalue"}
        self.assertEqual(evidence._reject(opt, usage(7), p, order), "output_rank")
        self.assertEqual(evidence._reject(opt, usage(12), p, order), "")
        p.aliases.add("")
        self.assertEqual(evidence._reject(opt, usage(7), p, order), "")

    def test_unreal_suffixes_must_match_the_actual_serial(self):
        label = "K2Node_Event_cardDestroyed"
        forms = {("Event", 0): (label, 5)}
        self.assertEqual(evidence._alias(label+"_1", 2), label.casefold())
        self.assertEqual(evidence._alias(label+"_2", 2), "")
        self.assertEqual(evidence.formal("Event", 0, (12, 2), forms, {10: "intproperty"})["alias"], label+"_1")
        self.assertEqual(evidence.formal("Event", 0, (12, 0), forms, {})["alias"], label)
        self.assertIsNone(evidence.formal("Event", 1, (12, 0), forms, {}))
        self.assertIsNone(evidence.formal("Event", 0, (12, 0), forms, {11: "nameproperty"}))
        self.assertIsNone(evidence.formal("Event", 0, (12, 0), {("Event", 0): (label, 1)}, {}))

    def test_inherited_field_requires_a_unique_lexical_gap_and_two_cards(self):
        props = [dict(index=15, suffix=0, scope="inherited", name=None)]
        u = SimpleNamespace(fields=dict(anchors=[(14, "engine"), (17, "enumproperty")], members=props))
        sol = SimpleNamespace(choices={})
        names = {evidence.ENTERED: {"one"}}
        self.assertFalse(evidence.fields(u, names, sol))
        names[evidence.ENTERED].add("two")
        self.assertEqual(evidence.fields(u, names, sol)[15]["name"], evidence.ENTERED)
        self.assertFalse(evidence.fields(u, {**names, "entryLabel": {"x"}}, sol))
        props.append(dict(index=16, suffix=0, scope="inherited", name=None))
        self.assertFalse(evidence.fields(u, names, sol))
        props.pop()
        props[0]["scope"] = "class"
        self.assertFalse(evidence.fields(u, names, sol))

    def test_an_observed_form_stays_ambiguous_and_no_frequency_tiebreak(self):
        candidates = {"A": dict(cards=10, outputs=[(1,)]), "B": dict(cards=0, outputs=[(1,)])}
        item = dict(status="ambiguous", candidates=candidates, sites=[dict(slot=1)])
        self.assertEqual(evidence.hypothesis(item), "A")
        self.assertEqual(item["status"], "ambiguous")
        candidates["B"]["cards"] = 1
        self.assertIsNone(evidence.hypothesis(item))
        candidates["B"]["outputs"] = [()]
        self.assertEqual(evidence.hypothesis(item), "A")
        candidates["A"]["cards"] = 1
        self.assertIsNone(evidence.hypothesis(item))

    def test_wrong_primitive_type_and_reused_damage_output_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "wrong_type"):
            checks._equal([False], [0], "wrong_type")
        oracle = checks.Oracle.__new__(checks.Oracle)
        oracle.program = dict(steps=[dict(op="call", args=[dict(var="result", scope="local")])])
        self.assertTrue(oracle._unread("result"))
        oracle.program["steps"].append(dict(op="jumpIfNot", cond=dict(var="result", scope="local")))
        self.assertFalse(oracle._unread("result"))

    def test_operator_and_receiver_pairs_refuse_changes_to_fixture(self):
        base = dict(layout="grant", mirror=True, other=True, entered=5, alternate=False, before_sha256="x",
                    after_sha256="x", conditions=[dict(pc=3, value=False)], calls=["query"], steps=1,
                    receiver_side=[1])
        changed = dict(base, after_sha256="y", conditions=[dict(pc=3, value=True)])
        pair = [dict(alternative=op, trial=dict(status="observed", cases=[row]))
                for op, row in zip(project.PAIR, (base, changed))]
        diff = checks.compare_operators(pair)
        self.assertEqual(diff["totals"], {"changed_effect": 1})
        self.assertIsNone(diff["winner"])
        changed["entered"] = 4
        with self.assertRaisesRegex(ValueError, "different_operator_control"):
            checks.compare_operators(pair)
        receiver = dict(base, alternate=True, receiver_side=[2], after_sha256="z")
        self.assertEqual(checks.compare_receiver([base, receiver]), {"changed_effect": 1})
        with self.assertRaisesRegex(ValueError, "different_receiver_control"):
            checks.compare_receiver([base, dict(receiver, before_sha256="z")])

    def test_bad_seed_is_rejected_before_reading_cards(self):
        for seed in (-1, True, 2**64):
            with self.assertRaisesRegex(ValueError, "invalid_seed"):
                operand_sources.inspect_operands(seed=seed)


@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "Steam data and independent KLink required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD or
                kernel_bridge._sha(alignment.HOME / "BotData/card-ir.json") != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("different client/reference pair")
        cls.report = operand_sources.inspect_operands(include_programs=True)

    def event(self, card, name, changed=False):
        return self.report["changed_cards" if changed else "cards"][card]["entries"][name]

    def test_leave_out_entire_cards_and_keep_known_symbol_errors(self):
        val = self.report["validation"]
        self.assertEqual(val["folds"], 5)
        self.assertGreaterEqual(val["counts"]["considered"], 7700)
        self.assertGreaterEqual(val["families"]["narrowed"]["matched"], 177)
        self.assertFalse(val["families"]["narrowed"].get("wrong"))
        self.assertGreaterEqual(val["families"]["field"]["matched"], 52)
        self.assertEqual(val["program_errors"], [])
        self.assertEqual({r["source"] for r in val["errors"]}, {"prior", "form"})
        self.assertEqual({r["proposed"] for r in val["errors"] if r["source"] == "form"},
                         {"CustomName1HasAttribute"})
        self.assertGreaterEqual(val["operations"]["isBuffedByCard"]["matched"], 97)
        self.assertGreaterEqual(val["operations"]["EqualEqual_IntInt"]["matched"], 28)
        self.assertGreaterEqual(val["event_formals"]["OnOtherCardDestroyed"]["matched"], 93)
        self.assertGreaterEqual(val["complete_entries"]["OnOtherCardDestroyed"]["identical"], 1)
        self.assertEqual(self.report["active_cards"], 0)
        self.assertFalse(self.report["bindings_reusable"] or self.report["normal_play_verified"])
        json.dumps(self.report, allow_nan=False, sort_keys=True)

    def test_card_id_buff_probe_separates_same_from_foreign_sources(self):
        entry, = self.event("card_unit_sampaio_regiment", "OnMoveToFrontline")["variants"]
        self.assertEqual(entry["operands"][0]["evidence"], "form")
        self.assertEqual(entry["operands"][0]["name"], "isBuffedByCard")
        self.assertFalse(entry["external_inputs"])
        tests = {v["layout"]: v for v in entry["trial"]["cases"]}
        self.assertEqual(tests["same"]["calls"], ["isBuffedByCard"])
        for flag in ("blank", "foreign"):
            self.assertIn("ChangeOperationCost", tests[flag]["calls"])
            self.assertLess(tests[flag]["cost"], tests["same"]["cost"])
        self.assertEqual(entry["trial"]["missing_edges"], [])

    def test_entry_turn_guard_and_actual_giver_are_separate(self):
        entry, = self.event("card_event_set_up_to_fall", "OnOtherCardDestroyed")["variants"]
        self.assertEqual(entry["normalized_inputs"][0]["alias"], "K2Node_Event_cardDestroyed")
        self.assertEqual(entry["used_inputs"], [0])
        cases = entry["trial"]["cases"]
        self.assertTrue(all("DrawCardsFromDeckBySide" not in c["calls"]
                            for c in cases if c["entered"] == 0 or c["layout"] in ("absent", "foreign")))
        pair = [c for c in cases if c["entered"] == 4 and c["layout"] == "grant"
                and c["other"] and not c["mirror"]]
        self.assertEqual([v["receiver_side"] for v in pair], [[2], [1]])
        self.assertNotEqual(pair[0]["zones"], pair[1]["zones"])
        self.assertFalse(entry["trial"]["receiver_semantics_verified"])

    def test_two_real_entries_retain_distinct_same_turn_hypotheses(self):
        for card in ("card_event_command_and_conquer", "card_event_the_pact_expands"):
            event = self.event(card, "OnOtherCardMoveToFrontline")
            self.assertIsNone(event["winner"])
            self.assertTrue(event["paired"])
            a, b = event["variants"]
            self.assertEqual((a["alternative"], b["alternative"]), project.PAIR)
            self.assertEqual(len(a["trial"]["missing_edges"]), 0)
            self.assertEqual(len(b["trial"]["missing_edges"]), 1)
            self.assertGreater(event["operator_comparison"]["totals"]["changed_effect"], 0)
            diff = [(x, y) for x, y in zip(a["program"]["steps"], b["program"]["steps"], strict=True) if x != y]
            (x, y), = diff
            self.assertEqual(dict(x, src=dict(x["src"], math=project.AT_LEAST)), y)
            self.assertEqual(a["result_uses"][0]["by_role"], [157])
            self.assertGreater(len(a["result_uses"][0]["raw"]), 1)

    def test_changed_cards_preserve_explicit_second_object_and_no_damage_output(self):
        event = "OnBeforeOtherCardAttacks"
        first, = self.event("card_unit_whirlwind", event, True)["variants"]
        second, = self.event("card_event_decoy_tactics", event, True)["variants"]
        self.assertEqual(first["external_inputs"], [1])
        self.assertEqual(second["external_inputs"], [1])
        self.assertEqual(first["operators"], ["EqualEqual_IntInt"])
        self.assertEqual(first["trial"]["unfilled_damage_outputs"], 2)
        self.assertTrue(all(bool(c["unfilled_damage_outputs"]) == (c["layout"] == "same")
                            for c in first["trial"]["cases"]))
        self.assertEqual(second["result_uses"][0]["by_role"], [60])
        self.assertFalse(second["result_uses"][0]["output_read"])
        self.assertEqual(second["trial"]["missing_edges"], [])
        self.assertTrue(all(not c["calls"] for c in second["trial"]["cases"] if c["layout"] == "null"))

    def test_repeatability_coverage_counts_include_the_open_branches(self):
        rows = [self.report["summary"], self.report["changed_summary"]]
        self.assertEqual(sum(r["cases"] for r in rows), 238)
        self.assertEqual(sum(r["original_cases"] for r in rows), 124)
        self.assertEqual(sum(r["alternate_cases"] for r in rows), 114)
        self.assertEqual(sum(r["total_edges"]-r["tested_edges"] for r in rows), 2)
        self.assertEqual(sum(r["different_receiver_effects"] for r in rows), 20)
        self.assertEqual(sum(r["different_operator_effects"] for r in rows), 16)
        for row in rows:
            self.assertEqual(row["trial_status"], {"observed": row["variants"]})


if __name__ == "__main__":
    unittest.main()
