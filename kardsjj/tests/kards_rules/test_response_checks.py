from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import response_checks as rc
from kards_rules.storage import digest


class Responses(unittest.TestCase):
    def setUp(self):
        self.first = dict(toggled=True, accepted=False, samples=[dict(accepted=False)])
        self.item = dict(id="a", kind="countermeasure", executable=False, grade="red",
                         static=dict(reference_match=True), official_id="a", compiled=True,
                         program_sha256="1", literal_cards=["b"], reaction=self.first, assumptions=[])
        self.evidence = dict(accepted=True, paired=True, grade="yellow", eligible=False,
                             settlement=dict(credits=2), control=dict(triggerCount=0),
                             experiment=dict(matched=True, opposite_results_equal=True))
        group = dict(name="a", seed=7, baseline=dict(sha256=digest(self.first)), observed=1,
                     repeatable=True, toggled=True, eligible=False, mode_order=["a", "a", "b", "c", "b"],
                     accepted=True, accepted_count=1, samples=[self.evidence])
        self.sample = dict(results={"a": group}, source={}, compile_failed={}, seed=7)

    def test_baseline_unmodified_and_dependencies_are_explicit(self):
        roster = dict(complete=True, catalog_sha256=rc.rarity.SNAPSHOT)
        rows = [self.item, dict(id="b", compiled=True, official_id="b", program_sha256="2")]
        helpers = dict(source=True, counter_outputs=True)
        plan = rc.plan(rows, {"a": self.first}, roster, helpers)
        self.assertEqual(plan["responses/paired"]["programs"], {"a": "1", "b": "2"})
        self.assertEqual(rc.attach(rows, self.sample)["added"], 1)
        self.assertEqual(self.item["grade"], "yellow")
        self.assertFalse(self.item["reaction"]["accepted"])
        self.assertTrue(self.item["response"]["accepted"])
        self.assertFalse(rc.plan(rows, {"a": dict(self.first, accepted=True)}, roster, helpers))

    def test_old_measurements_or_counterexample_block_promotion(self):
        self.first["extra"] = 1
        with self.assertRaises(ValueError):
            rc.attach([self.item], self.sample)
        self.first.pop("extra")
        self.evidence["control"]["triggerCount"] = 1
        with self.assertRaises(ValueError):
            rc.attach([self.item], self.sample)
        self.assertFalse(self.item["executable"])
        self.assertEqual(self.item["grade"], "red")
