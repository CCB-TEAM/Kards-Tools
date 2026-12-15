"""Probe direct, current-version entries only. No game, account or deck required."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import (alignment, asset_registry, helper_evidence, inventory, kernel_bridge,
                         more_helpers, novel_candidates as novel, novel_trials, symbol_evidence)
from kards_rules.novel_trials import contracts, scenes


class Arguments(unittest.TestCase):
    def test_two_objects_are_explicit_even_when_null(self):
        for target in ([2], [], [2, True], [2, 31], [2, 42, 43]):
            with self.assertRaises(ValueError):
                scenes.binding_values("OnPlayedFromHand", target)
        self.assertEqual(scenes.binding_values("OnPlayedFromHand", [None, 42]), [None, {"card": 42}])
        self.assertEqual(scenes.binding_values("OnPlayedFromHand", [2, None]), [{"card": 2}, None])
        self.assertNotIn("insufficient", dict(scenes.variants("OnPlayedFromHand", 0)))

    def test_movement_arguments_are_not_object_ids(self):
        for values in ([0, 0], [False, True], [True, None]):
            with self.assertRaises(ValueError):
                scenes.binding_values("OnMoveToFrontline", values)
        self.assertEqual(scenes.binding_values("OnMoveToFrontline", [False, 0]), [False, 0])

    def test_no_implicit_target_or_aliased_target(self):
        first, second = (9, 0), (8, 1)
        names = {first: (0, "primary"), second: (1, "separate")}
        alias = dict(var="primary", scope="local")
        for node, value, kind in [(("var", second), alias, "object"),
                                  (("on", ("var", second), ("member", 12)),
                                   dict(var="cardID", scope="instance", ctx=alias), "num")]:
            with self.assertRaisesRegex(ValueError, "input_binding"):
                contracts._match_arg(node, value, kind, names, set())


@unittest.skipUnless(inventory.STEAM.is_file() and kernel_bridge._library(alignment.HOME).is_file()
                     and shutil.which("dotnet"), "local client, independent KLink and dotnet SDK required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD or
                kernel_bridge._sha(alignment.HOME / "BotData/card-ir.json") != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("fixtures apply only to the reviewed client and reference pair")
        cls.data = asset_registry.augment(inventory.scan())
        cls.candidates = novel.inspect_candidates(inventory_result=cls.data, include_programs=True)
        cls.report = novel_trials.inspect_trials(inventory_result=cls.data, candidates=cls.candidates)
        cls.entries = {k: next(iter(v["entries"].values())) for k, v in cls.report["cards"].items()}

    def test_quarantined_observations_never_serialize_programs_or_claim_play(self):
        report = self.report
        self.assertEqual(report["grade"], "yellow")
        self.assertEqual(report["scope"], "direct_entry")
        self.assertFalse(report["active_cards"] or report["whole_card"] or report["execution_verified"])
        self.assertNotIn('"program"', json.dumps(report, allow_nan=False))
        self.assertEqual(report["source"]["kernel"]["dll_sha256"], kernel_bridge.kernel_info()["dll_sha256"])
        self.assertEqual(report["summary"]["entry_status"], {"dependency_gap": 2, "projection_matched": 7})
        self.assertEqual(report["summary"]["cases"], 55)
        self.assertEqual(report["summary"]["entered"], 49)
        self.assertEqual(report["changed_summary"]["entry_status"], {"projection_matched": 1})

    def test_insufficient_credits_use_the_unmodified_kernel_rejection_path(self):
        gated = [v["cases"]["insufficient"] for v in self.entries.values() if "insufficient" in v["cases"]]
        self.assertEqual(len(gated), 6)
        for case in gated:
            self.assertEqual(case["status"], "credit_rejected")
            self.assertEqual(case["kredits"] + 1, case["cost"])
            self.assertEqual(case["reason"], "kredit 不足")
            self.assertFalse(case["entered"] or case["events"] or case["pcs"] or case["slots"])
            self.assertIs(case["played"], False)
            self.assertIs(case["can_play"], False)

    def test_distinct_slots_and_order_on_normal_null_swapped_and_replaced(self):
        dual = [k for k, v in self.entries.items() if v["external_inputs"] == [1]]
        self.assertEqual(len(dual), 3)
        for key in dual:
            cases = self.entries[key]["cases"]
            custom = cases["normal"]["events"][0]["name"] == "ZActionCustomAbilityAdd"
            for name in ("normal", "first_null", "second_null", "both_null", "swapped", "second_replaced"):
                case = cases[name]
                self.assertEqual(case["status"], "projection_matched")
                a, b = case["arguments"]
                self.assertEqual(case["slots"]["__input_1"], {"card": b} if b else None)
                self.assertEqual(case["slots"]["K2Node_Event_targetCard"], {"card": a} if a else None)
                ids = [event["fields"]["cardID"] for event in case["events"]]
                expected = [v for v in (a, b) if v] if custom else [b, a] if a and b else []
                self.assertEqual(ids, expected)

    def test_selector_without_callback_is_a_gap_even_if_a_later_action_fires(self):
        gaps = [v["cases"]["normal"] for v in self.entries.values() if v["status"] == "dependency_gap"]
        self.assertEqual(len(gaps), 2)
        self.assertTrue(all(v["missing"] == ["GetChooseSpawnCards"] for v in gaps))
        self.assertEqual(sorted(len(x["events"]) for x in gaps), [0, 1])
        self.assertEqual(self.report["summary"]["unwritten_unused"], {"DamageCard": 10, "MakeCardsFight": 14})

    def test_move_uses_actual_side_and_pure_functions_return_two_even_on_null(self):
        count = 0
        for group in ("cards", "changed_cards"):
            for card in self.report[group].values():
                for name, row in card["entries"].items():
                    if name == "GetPlayFromHandDamage":
                        count += 1
                        for case in row["cases"].values():
                            self.assertEqual(case["slots"]["damage"], 2)
                            self.assertFalse(case["events"])
                    if name == "OnMoveToFrontline":
                        calls = row["cases"]
                        self.assertEqual(calls["normal"]["events"][0]["fields"]["cardID"], 1)
                        self.assertEqual(calls["mirror"]["events"][0]["fields"]["cardID"], 41)
        self.assertEqual(count, 3)

    def test_source_recheck_rejects_resigned_wrong_alias_or_output_parameter(self):
        lib = symbol_evidence._library(helper_evidence._read(inventory.STEAM))
        key = "card_event_brandenburgers"
        item = next(x for x in self.data["cards"] if x["id"] == key)
        body = inventory.read_record(item)
        for defect in ("input_binding", "output_positions", "call_binding", "projection_changed"):
            entry = deepcopy(self.candidates["cards"][key]["entries"][0])
            row = entry["program"]["steps"][0]
            if defect == "input_binding":
                row["args"][1] = row["args"][0]
            elif defect == "output_positions":
                row["outs"][0]["param"] = 2
                entry["effects"][0]["outs"] = [2]
            elif defect == "call_binding":
                row["values"] = [{"int": 9}]
            entry["projected_sha256"] = novel._digest(entry["program"])
            if defect == "projection_changed":
                row["args"][1] = {"int": 9}
            with self.assertRaisesRegex(ValueError, defect):
                contracts.check(item, body, entry, lib)

    def test_stale_source_requires_regeneration(self):
        altered = dict(self.candidates, source=dict(self.candidates["source"], steam_build="1"))
        with self.assertRaisesRegex(ValueError, "source_changed"):
            novel_trials.inspect_trials(inventory_result=self.data, candidates=altered)


if __name__ == "__main__":
    unittest.main(verbosity=2)
