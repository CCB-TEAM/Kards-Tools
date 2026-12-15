"""Independent catalog join and dependency invalidation for the optional host field."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import analysis, asset_registry, exile_fields, inventory, pipeline


class ExileFields(unittest.TestCase):
    def test_absence_is_not_an_unknown_byte_or_catalog_type(self):
        self.assertIsNone(exile_fields.binding({}, False))
        profile = dict(exile_code=2, exile_faction="Britain")
        self.assertEqual(exile_fields.binding(profile, "Britain"), "Britain")
        for data, expected in (({}, 0), ({}, True), ({}, "France"), (profile, "France"),
                               (dict(profile, exile_code=0), False), (dict(profile, exile_code=True), "Germany"),
                               (dict(profile, exile_code=99), "Britain"), (dict(exile_faction="Britain"), "Britain")):
            with self.subTest(data=data, expected=expected), self.assertRaises(ValueError):
                exile_fields.binding(data, expected)

    def test_snapshot_only_change_schedules_exile_reader_and_its_callers(self):
        def card(key, *deps):
            return dict(id=key, official_id=key, category="active", edition="Basic", import_id=key,
                        official_status="matched", executable=False, sha256=key, dependencies=list(deps))
        orig = [card("witness"), card("reader", "IsExile"), card("caller", "reader"), card("other")]
        previous = dict(cards=[pipeline._prior_card(r) for r in orig])
        self.assertFalse(pipeline.impact(orig, previous))
        self.assertEqual(pipeline.impact([dict(orig[0], catalog_exile="Britain"), *orig[1:]], previous),
                         {"witness", "reader", "caller"})

    @unittest.skipUnless(inventory.STEAM.is_file(), "local client not present")
    def test_current_local_records_against_snapshot_and_one_changed_byte(self):
        inv = inventory.scan()
        if inv["source"]["steam_build"] != "27198077" or not inv["catalog"].get("available"):
            self.skipTest("pinned snapshot not available")
        inv = asset_registry.augment(inv, inventory.STEAM)
        rows = []
        for item in inv["cards"]:
            if not item.get("official_id"):
                continue
            current = analysis.read_record(item, inventory.STEAM)
            rows.append(dict(item, extracted=True, static=analysis._profile(item, current)))
        result = exile_fields.audit(rows, inv["catalog"])
        self.assertEqual(result["status"], "matched", result.get("reason"))
        self.assertEqual((result["positive"], result["negative"], result["compared"]), (17, 1728, 1745))
        self.assertFalse(result["effect_verified"])
        self.assertEqual(result["hosts"], {r["id"]: r["catalog_exile"] for r in rows if r.get("catalog_exile")})
        selected = next(r for r in rows if r.get("catalog_exile"))
        selected["static"]["exile_code"] = 99
        changed = exile_fields.audit(rows, inv["catalog"])
        self.assertEqual(changed["conflicts"], {selected["id"]: "exile_faction_unknown"})
        self.assertEqual((changed["positive"], changed["negative"]), (16, 1728))


if __name__ == "__main__":
    unittest.main()
