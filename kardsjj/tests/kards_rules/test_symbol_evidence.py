"""Whole-card held-out symbol diagnostics. A candidate never grants execution."""
import itertools
import json
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, extra_signatures, helper_evidence, inventory, more_helpers
from kards_rules import symbol_evidence as symbols


def site(*pins, owner=3, pc=0):
    return symbols._Site(owner, pc, 5, 0, "member", (*pins, symbols._Pin("?", "unused")))


class Constraints(unittest.TestCase):
    def test_monotone_intersection_matches_every_complete_solution(self):
        for possibilities in ([[1, 2], [2, 3], [3]], [[2, 4], [3, 5, 6], [5, 7]], [[9, 1, 4]]):
            valid = [p for p in itertools.product(*possibilities)
                     if all(a < b for a, b in zip(p, p[1:]))]
            expected = [sorted(set(column)) for column in zip(*valid)]
            self.assertEqual(symbols._chains(possibilities), expected)
        for impossible in ([[2], [1]], [[1, 2], [1, 2], [1, 2]], [[]]):
            with self.assertRaises(ValueError):
                symbols._chains(impossible)

    def test_equal_numeric_literals_may_have_distinct_parameter_types(self):
        reader = symbols._Reader(bytes([0x24, 1, 0x2C, 1, 0x26]))
        nodes = [reader.expr() for _ in range(3)]
        self.assertTrue(all(n == ("const", 1) for n in nodes))
        self.assertEqual([symbols._pin(n, None, reader.ops).kind for n in nodes], ["byte", "num", "num"])

    def test_all_sites_output_order_and_same_field_type_must_agree(self):
        a = symbols._Pin("num", "var", 12)
        b = symbols._Pin("bool", "var", 13)
        field = symbols._Pin("?", "member", 22)
        signature = (("num", True, 31), ("bool", True, 36))
        self.assertTrue(symbols._compatible_declaration([site(a, b)], signature))
        for sites in ([site(a, b), site(a, a)], [site(a, symbols._Pin("bool", "const"))],
                      [site(a, symbols._Pin("bool", "var", 10))]):
            self.assertFalse(symbols._compatible_declaration(sites, signature))
        self.assertFalse(symbols._compatible_declaration(
            [site(field, field)], (("num", False, 31), ("bool", False, 36))))

    def test_identical_signatures_remain_ambiguous_without_independent_rank(self):
        observed = site(symbols._Pin("num", "const"))
        table = {("demo" + name): (
            symbols._Card({}, {(symbols.DYNAMIC, 9): [observed]}),
            alignment.Symbols(methods={(symbols.DYNAMIC, 9): name}, members={(5,): "cardFunction"}))
            for name in ("Drain", "Fill")}
        signature = (("num", False, 4),)
        model = symbols._fit(table, {2: signature, 3: signature})
        card = symbols._Card({}, {(symbols.DYNAMIC, 16): [observed]})
        result, = symbols._rows(card, model)
        self.assertEqual(result["candidates"], ["Drain", "Fill"])
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["name"])
        card.groups[(symbols.DYNAMIC, 19)] = [observed]
        ordered = symbols._rows(card, model)
        self.assertEqual([r["name"] for r in ordered], ["Drain", "Fill"])
        self.assertTrue(all(not r["exclusive"] for r in ordered))

    def test_unknown_build_cannot_inherit_public_symbol_markers(self):
        self.assertEqual(symbols._public_markers(inventory.STEAM.parent / "missing" / "test.acf"),
                         {"status": "missing"})

    def test_negative_import_order_needs_independent_cards_and_no_counterexample(self):
        keys = ((symbols.IMPORT, -19), (symbols.IMPORT, -22))
        card = symbols._Card({}, {k: [] for k in keys})
        pair = ("Zulu", "Alpha")
        def sample(names):
            return card, alignment.Symbols(methods=dict(zip(keys, names)))
        rows = {"a": sample(pair)}
        self.assertFalse(symbols._import_order(rows))
        rows["b"] = sample(pair)
        self.assertEqual(symbols._import_order(rows), {pair})
        rows["c"] = sample(pair[::-1])
        self.assertFalse(symbols._import_order(rows))


@unittest.skipUnless(inventory.STEAM.is_file() and (alignment.HOME / "BotData/card-ir.json").is_file(),
                     "local reviewed installation and KLink index required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (inventory._build(inventory.STEAM) != helper_evidence.BUILD
                or alignment.load_index()[1] != more_helpers.IR_DIGEST):
            raise unittest.SkipTest("only the reviewed source pair has a fixture")
        cls.report = symbols.inspect_symbols()

    def test_heldout_excludes_whole_card_and_reports_disagreements(self):
        report = self.report
        self.assertFalse(report["bindings_reusable"] or report["execution_verified"])
        training = report["training"]
        self.assertGreaterEqual(training["cards"], 1600)
        self.assertGreaterEqual(training["method_names"], 310)
        self.assertEqual(training["declarations"], 300)
        self.assertGreaterEqual(training["unique_declarations"], 160)
        cv = report["validation"]
        self.assertEqual(sum(cv["sizes"]), training["cards"])
        self.assertEqual(len(cv["sizes"]), 5)
        totals = cv["summary"]
        self.assertEqual(totals["correct"] + totals["wrong"], totals["unique"])
        self.assertEqual(totals["wrong"], len(cv["errors"]))
        self.assertGreaterEqual(totals["exclusive"], 1800)
        self.assertEqual(totals["exclusive_wrong"], 0)
        self.assertGreater(totals["ambiguous"], 0)
        self.assertGreaterEqual(totals["correct"], 6500)
        self.assertEqual(sum(totals[s] for s in ("unique", "ambiguous", "conflict", "unknown")), totals["total"])

    def test_independently_identified_helpers_agree_with_unsupervised_declarations(self):
        base = helper_evidence.inspect_helpers()
        known = {k: v["routine"] for group in (base["helpers"], base["spawn"]["wrappers"],
                 more_helpers.inspect_more_helpers()["helpers"], extra_signatures.inspect_extra_signatures()["helpers"])
                 for k, v in group.items()}
        known.update(GetTargetedCard=base["control"]["single_target"],
                     TakeControlOfEnemyUnit=base["control"]["take_routine"], DamageCard=51)
        self.assertGreaterEqual(len(known), 41)
        for key, routine in known.items():
            item = self.report["shared"][key]
            self.assertEqual(item["routines"], [routine], key)
            self.assertFalse(item["execution_verified"])
        ambiguous = self.report["shared"]["GetCardsInHandBySide"]
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertEqual(ambiguous["routines"], [121, 122])

    def test_new_official_cards_have_no_silent_promotions(self):
        summary = self.report["summary"]
        self.assertEqual((summary["cards"], summary["dynamic_cards"]), (95, 94))
        self.assertEqual(summary["families"]["dynamic"]["total"], 355)
        self.assertGreaterEqual(summary["exclusive"], 100)
        self.assertGreater(summary["ambiguous"], 0)
        self.assertGreater(summary["unknown"], 0)
        for calls in self.report["cards"].values():
            for item in calls:
                if item["status"] != "unique":
                    self.assertIsNone(item["name"])
                    self.assertFalse(item["exclusive"])
                if item["exclusive"]:
                    self.assertEqual(len(item["shared_slots"]), 1)
                    self.assertEqual(self.report["shared"][item["name"]]["routines"], item["shared_slots"])
        json.dumps(self.report, ensure_ascii=False, allow_nan=False)

    def test_two_target_candidates_do_not_replace_missing_reference_labels(self):
        novel = self.report["new_symbols"]
        if novel["source"]["status"] != "found":
            self.assertFalse(novel["hints"])
            return
        self.assertEqual(novel["candidate_counts"], {"BoardHasValidSecondTarget": 11, "GetTwoTargetedCards": 12})
        rows = self.report["cards"]["card_event_code_talkers"]
        self.assertEqual({v["separate_hint"]: v["shared_slots"] for v in rows if "separate_hint" in v},
                         {"BoardHasValidSecondTarget": [27], "GetTwoTargetedCards": [158]})
        self.assertTrue(all(v["name"] is None for v in rows if "separate_hint" in v))

    def test_control_is_recovered_but_two_parameter_shape_alone_is_not_unique(self):
        heldout = self.report["validation"]["transfer_holdouts"]
        self.assertIn("card_event_minority_recruits", {row["id"] for row in heldout})
        for row in heldout:
            self.assertEqual(row["candidates"], ["TakeControlOfEnemyUnit"])
        action, = [row for row in self.report["cards"]["card_event_code_talkers"]
                   if row["name"] == "TakeControlOfEnemyUnit"]
        self.assertGreaterEqual(len(action["sites"]), 2)
        self.assertFalse(action["exclusive"])
        self.assertTrue({220, 291} <= set(action["shared_slots"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
