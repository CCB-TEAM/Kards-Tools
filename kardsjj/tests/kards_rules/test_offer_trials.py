from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import diagnostics, offer_trials
from kards_rules.storage import digest


def card():
    return dict(id="c", official_id="real", grade="red", compiled=True, program_sha256="abc",
                executable=False, static={"sha256": "a"})


def runs():
    paths = []
    for k in range(3):
        paths.append(dict(index=k, before={"funds": 3}, after={"funds": 0}, can=True, played=True,
                          repeatable=True, pick_matched=True, created_matched=True, delta_matched=True,
                          waiting=False, eligible=False, issues=[] if not k else ["unresolved_dependencies"],
                          diagnostics={}, dependencies={} if not k else {"extra": ["missing"]},
                          selected=str(k), offered=["0", "1", "2"], settled=k == 0))
    return {"a": dict(seed=44, eligible=False, card_verified=False, paths=3, picks=3, creations=3, deltas=3,
                      settled=1, results={"c": dict(paths=paths, issues=[])})}


class OfferBatches(unittest.TestCase):
    def test_plan_unique_seeds_and_requires_full_roster(self):
        data = dict(matrix_matched=True, results={"c": dict(choice_matched=True, program_sha256="abc")})
        self.assertFalse(offer_trials.plan([card()], data, {}, 1))
        tasks = offer_trials.plan([card()], data, dict(complete=True), 1)
        self.assertEqual(len({p["seed"] for p in tasks.values()}), 5)
        self.assertEqual(tasks["offers/0"]["seed"], 1)
        data["results"]["c"]["program_sha256"] = "stale"
        with self.assertRaises(ValueError):
            offer_trials.plan([card()], data, dict(complete=True), 1)

    def test_settled_count_is_one_card_across_seeds(self):
        row, groups = card(), runs()
        groups["b"] = dict(deepcopy(groups["a"]), seed=2)
        result = offer_trials.attach([row], groups)
        self.assertEqual((result["added"], result["confirmed"], result["settled"]), (["c"], ["c"], 2))
        self.assertEqual((row["grade"], row["offers"]["accepted"]), ("yellow", 2))
        self.assertEqual(result["path_issues"], {"unresolved_dependencies": 4})

    def test_mismatches_fail_closed(self):
        for key, bad in (("selected", "other"), ("played", False), ("can", False), ("eligible", True),
                         ("waiting", True), ("issues", ["pending"]), ("dependencies", {"x": ["?"]}),
                         ("repeatable", False), ("diagnostics", {"warning": ["?"]}), ("delta_matched", False)):
            group = runs()
            group["a"]["results"]["c"]["paths"][0][key] = bad
            with self.subTest(field=key), self.assertRaises(ValueError):
                offer_trials.attach([card()], group)
        group = runs()
        group["a"]["picks"] += 1
        with self.assertRaises(ValueError):
            offer_trials.attach([card()], group)

    def test_static_samples_do_not_promote_cards(self):
        row = card()
        samples = [{"owner": 2}, {"owner": 1}]
        checks = {"Guard": dict(verified=True, samples=samples, sha256=digest(samples), scope="constructed_action")}
        payload = dict(source={}, units={"c": dict(name="c", repeated=True, basic_verified=True, profile_sha256="a",
                                                 verified_keywords=["Guard"], checks=checks)})
        report = dict(cards=[row])
        diagnostics.attach_units(report, payload)
        self.assertEqual(row["grade"], "red")
        self.assertFalse(row["executable"])
        self.assertEqual(row["unit_actions"]["checks"]["Guard"]["samples"], 2)
        self.assertEqual(report["unit_actions"]["passed_cases"], 2)
        self.assertEqual(len(checks["Guard"]["samples"]), 2)
        samples.pop()
        with self.assertRaises(ValueError):
            diagnostics.attach_units(report, payload)
