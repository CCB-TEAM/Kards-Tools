"""Official static membership and field-local query evidence. No client or service."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import catalog, pool
from kards_rules.storage import digest


class PoolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "catalog.json"
        self.rows, self.faces, self.old = [], [], {}
        self.words = {}
        for name, section in (("base_vet", "Special"), ("base", "reserved"),
                              ("spawn", "OnlySpawnable"), ("new", "CallToArms"),
                              ("live", "Base"), ("rotated", "reserved")):
            edition = "Base" if section == "reserved" else section
            group = "spawnable" if edition == "OnlySpawnable" else "reserved" if section == "reserved" else "active"
            key = "card_unit_" + name
            face = dict(id=key, official_id=name, import_id=str(len(self.faces)), edition=edition,
                        reserved=group == "reserved", kind="infantry", cost=2, attack=3, defense=4,
                        operation_cost=1, faction="Japan" if name == "new" else "USA")
            self.faces.append(face)
            stats = dict(kind=face["kind"], faction=face["faction"], cost=2, attack=3, defense=4,
                         operation_cost=1, card_set=pool.EDITION_NAMES.get(edition, edition), rarity="Common",
                         range=1)
            profile = dict(id=key, steam_build="101", sha256=digest(key), stats=stats, keywords=["Guard"],
                           cipher=0, target_tax=0, heavy_armor=0, reference_pinned=True)
            self.rows.append(dict(face, category=group, static=profile, status="matched",
                                  official_status="matched", extracted=True, sha256=digest(key)))
            if name != "new":
                self.old[key] = dict(name=key, type="infantry", faction="USA", kredits=1 if name=="live" else 2,
                                     operationcost=1, attack=3, defense=4, rarity="Common", range=1,
                                     cardSet=stats["card_set"], heavyArmor=0, cipher=0, targetTax=0)
                self.words[key] = (["Guard"], 0)
        self.rows.extend([{"id": "card_location_berlin"}, {"id": "fixture_anon"}, {"id": "card_unit_diy"}])
        self.old["card_location_berlin"] = {"name": "card_location_berlin"}
        self.legacy = self.enterContext(patch.object(pool, "_legacy", return_value=(
            self.old, self.words, {"card_unit_live", "card_unit_base"})))
        self.meta = self.save(self.path, "101")

    def save(self, path, build):
        catalog.save_snapshot(dict(steam_build=build, source="https://herokuapi.kards.com/graphql",
                                   observed="test", cards=self.faces), path)
        snap = catalog.load_snapshot(build, path)
        meta = {k: v for k, v in snap.items() if k != "cards"}
        return dict(meta, total=6, matched=6, categories=dict(active=3, reserved=2, spawnable=1))

    def build(self):
        return pool.build_pool(self.rows, self.meta, snapshot=self.path)

    def test_strict_membership_and_disjoint_pools(self):
        before = deepcopy(self.rows)
        p = self.build()
        self.assertTrue(p["complete"])
        self.assertEqual(self.rows, before)
        self.assertEqual(set(p["definitions"]), {r["id"] for r in self.faces})
        self.assertEqual(pool.query(p)["ids"], ["card_unit_base_vet", "card_unit_live", "card_unit_new"])
        self.assertEqual(pool.query(p, categories="reserved")["ids"], ["card_unit_base", "card_unit_rotated"])
        self.assertEqual(pool.query(p, categories="spawnable")["ids"], ["card_unit_spawn"])
        self.assertEqual(pool.query(p, {"ordinary": True})["ids"], ["card_unit_live", "card_unit_new"])
        self.assertFalse(p["live_equivalent"])
        self.assertEqual(len(pool.query(p, categories=pool.CATEGORIES)["ids"]), 6)

    def test_old_rotation_and_variant_fallback_never_change_the_current_definition(self):
        p = self.build()
        self.assertEqual(p["legacy"]["new"], ["card_unit_new"])
        self.assertEqual(p["legacy"]["returned"], ["card_unit_live"])
        self.assertEqual(p["legacy"]["moved_to_reserved"], ["card_unit_rotated"])
        self.assertEqual(p["legacy"]["suffix_fallback"], ["card_unit_base_vet"])
        self.assertEqual(p["legacy"]["outside_catalog"], 1)
        self.assertEqual(p["legacy"]["differences"], {"card_unit_live": ["cost"]})
        self.assertEqual(p["definitions"]["card_unit_live"]["cost"], 2)
        self.assertEqual(pool.query(p, {"cost": 2})["confirmed"], 3)
        self.assertFalse(p["definitions"]["card_unit_base_vet"]["reserved"])
        summary = pool.summary(p)
        self.assertEqual(summary["ordinary_active"], 2)
        self.assertNotIn("definitions", json.dumps(summary))

    def test_three_valued_filtering_unknown_fields_cannot_bias_random_selection(self):
        p = self.build()
        uncertain = pool.query(p, {"keywords": "Guard"})
        self.assertEqual(uncertain["uncertain"], ["card_unit_new"])
        self.assertEqual(uncertain["ids"], [])
        self.assertFalse(uncertain["ok"])
        self.assertTrue(pool.query(p, {"rarity": "Rare", "faction": "USA"})["ok"])
        self.assertFalse(pool.query(p, {"ordinary": True}, fields=["rarity"])["ok"])
        self.assertTrue(pool.query(p, {"faction": "USA"}, fields=["rarity"])["ok"])
        self.assertEqual(pool.query(p, {"kind": ("infantry", "tank"), "cost": {"min": 2, "max": 4},
                                        "attack": {"min": 3}})["confirmed"], 3)
        for filters in ({"is_unit": 1}, {"cost": True}, {"cost": {"min": 5, "max": 1}},
                        {"keywords": "Unknown"}, {"server_blacklist": False}):
            self.assertFalse(pool.query(p, filters)["ok"])

    def test_independent_field_conflicts_and_missing_old_reference(self):
        self.rows[4]["static"]["stats"]["cost"] = 10
        p = self.build()
        self.assertFalse(pool.query(p, {"cost": 1})["ok"])
        self.assertTrue(pool.query(p, {"kind": "infantry"})["ok"])
        self.assertTrue(pool.query(p, {"cost": 1}, categories="reserved")["ok"])
        self.assertNotIn("cost", p["definitions"]["card_unit_live"])
        self.legacy.side_effect = OSError("missing independent reference")
        p = self.build()
        self.assertFalse(p["legacy"]["available"])
        self.assertTrue(pool.query(p, {"attack": 3})["ok"])
        self.assertFalse(pool.query(p, {"rarity": "Common"})["ok"])

    def test_duplicate_and_mixed_inputs_fail_closed(self):
        self.rows.append(self.rows[0])
        self.assertFalse(self.build()["complete"])
        self.rows.pop()
        self.rows[0]["static"]["steam_build"] = "999"
        self.assertFalse(self.build()["complete"])
        self.rows[0]["static"]["steam_build"] = "101"
        self.meta["categories"]["active"] = 100
        self.assertFalse(self.build()["complete"])
        self.meta["categories"]["active"] = 3
        self.meta["sha256"] = "0"*64
        self.assertFalse(self.build()["complete"])
        for key in ("id", "official_id", "import_id"):
            item = self.faces[0][key]
            self.faces[0][key] = self.faces[1][key]
            self.path = self.path.with_name(key + ".json")
            self.meta = self.save(self.path, "101")
            result = self.build()
            self.assertFalse(result["complete"])
            self.assertFalse(pool.query(result)["ok"])
            self.assertEqual(result["definitions"], {})
            self.faces[0][key] = item

    def test_known_build_membership_pin_uses_public_metadata_only(self):
        if not (catalog.CATALOG_DIR / "27198077.json").is_file():
            self.skipTest("no local public catalog")
        cards = catalog.load_snapshot("27198077")["cards"]
        stats = Counter("spawnable" if c["edition"] == "OnlySpawnable" else
                        "reserved" if c["reserved"] else "active" for c in cards)
        self.assertEqual(stats, pool.COUNTS["27198077"])
        identity = digest(sorted(tuple(c[k] for k in (*pool.IDENTITY, "reserved")) for c in cards))
        self.assertEqual(identity, pool.POOL_ID["27198077"])


if __name__ == "__main__":
    unittest.main()
