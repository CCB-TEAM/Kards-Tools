"""Real KLink keyword matrix. All card selection is by checked profile properties."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import inventory
from kards_rules.alignment import HOME
from kards_rules.keyword_trials import probe_keywords
from kards_rules.keyword_trials.assertions import VARIANTS, check, check_pairs
from kards_rules.static_evidence import inspect_static


@unittest.skipUnless(inventory.STEAM.exists() and HOME.exists(), "requires local KLink and Steam data")
class KeywordTrials(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profiles = {k: p for k, p in inspect_static()["cards"].items() if p["eligible_for_probe"]}
        cls.results = probe_keywords(cls.profiles, HOME, 27198077)

    def rows(self, skill):
        card = next(r for r in self.results.values() if skill in r["checks"])
        return card["checks"][skill]["samples"], self.profiles[card["name"]]

    def sample(self, skill, variant, enabled=True):
        rows, profile = self.rows(skill)
        row = next(row for row in rows if row["scene"]["variant"] == variant
                   and row["scene"]["enabled"] is enabled)
        return deepcopy(row), profile

    def test_verified_static_profiles_only_and_no_rule_promotions(self):
        self.assertEqual(set(self.results), set(self.profiles))
        totals = Counter()
        for name, row in self.results.items():
            with self.subTest(name=name):
                self.assertTrue(row["repeated"] and row["basic_verified"])
                self.assertFalse(row["ok"] or row["eligible"] or row["effect_verified"] or row["executable"])
                self.assertEqual(row["unresolved"], {"1": {f"<card:{name}>": 1}, "2": {f"<card:{name}>": 1}})
                expected = set(self.profiles[name]["keywords"])
                if self.profiles[name]["heavy_armor"]:
                    expected.add("HeavyArmor")
                self.assertEqual(expected, set(row["verified_keywords"]))
                totals.update(row["verified_keywords"])
                for result in row["checks"].values():
                    self.assertTrue(result["verified"], result["issues"])
                    self.assertEqual({s["scene"]["owner"] for s in result["samples"]}, {1, 2})
        self.assertEqual(set(totals), set(VARIANTS) - {"Deployment", "Readiness"})
        self.assertGreaterEqual(sum(totals.values()), 60)

    def test_refuse_unverified_or_changed_profile(self):
        name, profile = next(iter(self.profiles.items()))
        for change in (dict(has_local_functions=True), dict(reference_pinned=False),
                       dict(unknowns=["external_attribute"]), dict(stats=dict(profile["stats"], attack=999)),
                       dict(keywords=["unverified"]), dict(eligible_for_probe=False)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                probe_keywords({name: {**profile, **change}}, HOME)

    def test_missing_effect_and_invalid_target_diagnostics_are_retained(self):
        for skill, variant, diagnostic in (
                ("Guard", "near", "<attack-on-guarded-target>"),
                ("Smokescreen", "defend", "<attack-on-smokescreen-target>"),
                ("Deployment", "play", None)):
            row, profile = self.sample(skill, variant)
            expected = diagnostic or f'<card:{profile["id"]}>'
            self.assertEqual({expected: 1}, row["unresolved"])
            if diagnostic:
                self.assertEqual(row["before"], row["after"])
                self.assertEqual([False], row["decisions"])
                self.assertFalse(row["legal"])
            for replacement in ({}, {expected: 1, "unknown": 1}):
                with self.assertRaises(ValueError):
                    check(row["scene"], profile, dict(row, unresolved=replacement))

    def test_pairs_require_refutations_and_mirrors(self):
        rows, profile = self.rows("Blitz")
        for invalid in (rows[:-1], rows + [rows[-1]], [r for r in rows if r["scene"]["owner"] == 1]):
            with self.assertRaises(ValueError):
                check_pairs("Blitz", profile, invalid)
        changed = deepcopy(rows)
        changed[1]["before"]["target"]["defense"] += 1
        with self.assertRaises(ValueError):
            check_pairs("Blitz", profile, changed)
        rows, profile = self.rows("Guard")
        changed = deepcopy(rows)
        changed[1]["decisions"] = changed[0]["decisions"]
        changed[1]["legal"] = changed[0]["legal"]
        changed[1]["after"] = changed[0]["after"]
        with self.assertRaises(ValueError):
            check_pairs("Guard", profile, changed)

    def test_armor_does_not_reduce_ordinary_effect_damage(self):
        for variant, amount_on, amount_off in (("minimum", 0, 1), ("combat", 1, 2), ("effect", 2, 2)):
            for enabled, amount in ((True, amount_on), (False, amount_off)):
                row, _ = self.sample("HeavyArmor", variant, enabled)
                self.assertEqual(amount, row["before"]["source"]["defense"] - row["after"]["source"]["defense"])

    def test_reject_corrupted_observations(self):
        cases = (
            ("Blitz", "new", lambda r: r["after"].update(credits=99)),
            ("Guard", "near", lambda r: r["before"]["target"].update(slot=3)),
            ("Fury", "quota", lambda r: r["decisions"].__setitem__(2, True)),
            ("Smokescreen", "attack", lambda r: r["after"]["source"]["words"].append("Smokescreen")),
            ("Ambush", "lethal", lambda r: r["before"]["source"].update(hasBeenAttackedThisTurn=True)),
            ("Shock", "hq", lambda r: r["after"]["source"]["words"].remove("Shock")),
            ("HeavyArmor", "combat", lambda r: r["after"]["target"].update(defense=99)),
            ("Alpine", "two", lambda r: r["before"].update(alpinePeers=[])),
            ("Salvage", "enemy", lambda r: r["after"]["hand"][-1].update(salvagedCardId=0)),
            ("Mobilize", "own", lambda r: r["after"]["source"].update(attack=0)),
        )
        for skill, variant, mutate in cases:
            row, profile = self.sample(skill, variant)
            mutate(row)
            with self.subTest(skill=skill), self.assertRaises(ValueError):
                check(row["scene"], profile, row)


if __name__ == "__main__":
    unittest.main()
