"""No live game. Synthetic direct parent, declaration, callback and replay controls."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import asset_registry, innate_profiles as profiles, innate_trials as trials
from kards_rules.innate_trials import assertions, _driver
from kards_rules.storage import digest


def _fixture(name="card_unit_synthetic_vet", ability=None):
    stats = dict(kind="infantry", faction="Soviet", cost=3, operation_cost=1, attack=4,
                 defense=4, rarity="Common", card_set="Special", range=1)
    face = dict(id=name, edition="Special", **stats)
    parent = dict(id=name, native_parent_class=profiles.NATIVE, parent_class=profiles.NATIVE,
                  native_direct_parent=True, parent_verified=True, asset="/Game/Blueprints/Cards/Test/" + name,
                  faction=stats["faction"], card_set=stats["card_set"], is_data_only=True)
    row = dict(id=name, sha256=digest(name), asset=asset_registry._manifest_asset(parent["asset"]),
               is_data_only=True, category="active")
    slots = [1, 2, 3, 4, 6, 7, 8, 9, 14, 19, 24, 29, 112, 113]
    unknowns = ["variant_parent", "effect_type"]
    passive = {}
    if ability in ("lethal", "excess"):
        slots.append(53)
        unknowns.append("special_ability")
        passive[ability] = [0]
    if ability in ("target_tax", "cipher"):
        slots.append(11 if ability == "target_tax" else 55)
        unknowns.append("additional_parameters")
    p = dict(id=name, steam_build=profiles.static.BUILD, sha256=row["sha256"], stats=stats, status="matched",
             reference_match=True, base_match=True, keyword_match=True, differing_fields=[], reference_pinned=True,
             has_local_functions=False, trigger_count=0, suppression_trigger_count=0,
             trigger_indices=[], suppression_trigger_indices=[], has_deployment=False, has_destruction=False,
             custom_name_indices={}, select_target=False, wait_for_hand_target=False, choice_targets=[],
             keywords=[], heavy_armor=0, innate_abilities=passive, effect_type=13,
             target_tax=2 if ability == "target_tax" else 0, cipher=3 if ability == "cipher" else 0,
             numeric_slots=sorted(slots), unknowns=unknowns)
    return row, face, parent, p


class InnateProfiles(unittest.TestCase):
    def test_suffix_alone_never_proves_parent_and_registration_is_blocking(self):
        row, face, parent, p = _fixture()
        self.assertEqual(profiles._classify(row, face, parent, p)["scope"], "corroborated")
        for field, value in (("native_direct_parent", False), ("parent_verified", False),
                             ("is_data_only", False), ("parent_class", "unknown"), ("id", "alias")):
            result = profiles._classify(row, face, dict(parent, **{field: value}), p)
            self.assertEqual(result["scope"], "blocked")
        for bad in (dict(has_local_functions=True), dict(trigger_indices=[1]), dict(trigger_count=1),
                    dict(suppression_trigger_indices=[5]), dict(has_deployment=True), dict(has_destruction=True),
                    dict(custom_name_indices={"119": 2}), dict(keywords=["Deployment"]),
                    dict(unknowns=["unbound"]), dict(innate_abilities={"lethal": [3]}),
                    dict(numeric_slots=p["numeric_slots"]+[31]), dict(numeric_slots=p["numeric_slots"]+[38]),
                    dict(effect_type=12), dict(numeric_slots=p["numeric_slots"]+[28])):
            self.assertEqual(profiles._classify(row, face, parent, dict(p, **bad))["scope"], "blocked", bad)
        self.assertEqual(profiles._classify(row, dict(face, cost=6), parent, p)["scope"], "blocked")

    def test_opaque_names_and_fresh_token_have_explicit_weaker_scopes(self):
        row, face, parent, p = _fixture("card_unit_synthetic_new")
        p["numeric_slots"].append(32)
        record = profiles._classify(row, face, parent, p)
        self.assertEqual(record["scope"], "opaque_context")
        self.assertEqual(record["unknown_slots"], [32])
        p.update(status="no_reference", reference_match=False, unknowns=["no_reference"])
        self.assertEqual(profiles._classify(row, face, parent, p)["scope"], "blocked")
        p["effect_type"] = 0
        p["numeric_slots"] = [v for v in p["numeric_slots"] if v not in (29, 32)]
        parent["card_set"] = face["edition"] = p["stats"]["card_set"] = "OnlySpawnable"
        row["category"] = "spawnable"
        result = profiles._classify(row, face, parent, p)
        self.assertEqual(result["scope"], "face_only")
        self.assertFalse(result["matches_legacy"] or result["eligible"] or result["effect_verified"])

    def test_profiles_cannot_be_redirected_after_audit(self):
        row, face, parent, p = _fixture()
        rec = profiles._classify(row, face, parent, p)
        data = dict(build=profiles.static.BUILD, results={row["id"]: rec}, legacy={"pinned": 1}, catalog_sha256="a")
        data["input_sha256"] = digest(data["results"])
        rec["profile"]["trigger_count"] = 1
        with patch.object(_driver, "invoke") as engine:
            with self.assertRaises(ValueError):
                trials.run(data)
            data["input_sha256"] = digest(data["results"])
            rec["profile_sha256"] = digest(rec["profile"])
            data["input_sha256"] = digest(data["results"])
            with patch.object(trials.catalog, "load_snapshot", return_value=dict(
                    cards=[face], available=True, sha256="a")), patch.object(
                    trials.static, "load_reference", return_value=dict(pinned=True, hashes=data["legacy"])):
                with self.assertRaises(ValueError):
                    trials.run(data)
            engine.assert_not_called()

    @unittest.skipUnless(shutil.which("dotnet") and (profiles.HOME / "KLink.Bot").is_dir(),
                         "independent KLink required")
    def test_new_definitions_real_actions_and_rejection_controls(self):
        records = {}
        for i, skill in enumerate(("lethal", "excess", "target_tax", "cipher")):
            parts = _fixture(f"card_unit_synthetic_{i}_vet", skill)
            record = profiles._classify(*parts)
            self.assertEqual(record["scope"], "corroborated")
            records[record["id"]] = record
        audit = dict(results=records)
        selected = {k: r["profile"] for k, r in records.items()}
        cases = trials._suites(audit, selected, 3)
        raw, _ = _driver.invoke(profiles.HOME, selected, cases)
        results = trials._assess(audit, selected, 3, raw)
        for name, result in results.items():
            self.assertTrue(result["basic_verified"], (name, result))
            self.assertEqual(result["cases"], result["passed"])
            self.assertFalse(result["eligible"] or result["effect_verified"])
        for skill, variant, change in (
                ("move", "short", dict(credits=1)),
                ("lethal", "survive", dict(front=2)),
                ("excess", "overflow", dict(enemyHq=20)),
                ("target_tax", "short", dict(opponent=0)),
                ("cipher", "seen", dict(seen=[]))):
            idx = next(i for i, s in enumerate(cases["actions"])
                       if s["skill"] == skill and s["variant"] == variant and s["enabled"])
            row = deepcopy(raw["actions"][0][idx])
            scene = row["scene"]
            row["after"].update(change)
            with self.assertRaises(ValueError, msg=skill):
                assertions.check(scene, selected[scene["name"]], row)
        raw["actions"][1][0]["pending"] = True
        results = trials._assess(audit, selected, 3, raw)
        self.assertFalse(results[cases["actions"][0]["name"]]["basic_verified"])
        raw["actions"][0].pop()
        with self.assertRaises(ValueError):
            trials._assess(audit, selected, 3, raw)


if __name__ == "__main__":
    unittest.main()
