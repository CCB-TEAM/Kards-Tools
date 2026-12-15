"""Static declaration checks. Never launch the game or copy a client export."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import alignment, inventory, static_evidence as evidence


class Layout(unittest.TestCase):
    def test_masked_final_slot_does_not_supply_a_value(self):
        block = inventory.MARKER + struct.pack("<HHB", 0x601, 0x381, 1)
        self.assertEqual(evidence._header(block), ([1, 2, 3], len(block)))
        with self.assertRaises(ValueError):
            evidence._header(block[:-1] + b"\x00")
        with self.assertRaises(ValueError):
            evidence._header(block + inventory.MARKER)

    def test_shift_is_inferred_from_multiple_fields(self):
        fields = [1, 2, 3, 4, 6, 7, 8, 9, 12, 13, 14, 19, 24, 40, 112]
        stats = dict(cost=4, attack=1, defense=4, range=2, operation_cost=1)
        self.assertEqual(evidence._normalize([i + 3 for i in fields], stats), fields)
        with self.assertRaises(ValueError):
            evidence._normalize(fields[:-1], stats)
        with self.assertRaises(ValueError):
            evidence._normalize(fields + [i + 120 for i in fields], stats)

    def test_invalid_values_and_fragment_types_are_rejected(self):
        for slot, value in ((40, 0), (49, 2), (42, 0), (31, 999), (34, 1), (37, -1)):
            with self.subTest(slot=slot):
                cursor = evidence._Fields(struct.pack("<i", value) + inventory.TAG, 0)
                with self.assertRaises(ValueError):
                    cursor.properties([slot])

    def test_false_and_zero_cannot_be_substituted(self):
        row = dict(stats=dict(kind="tank", faction="Italy", cost=2, operation_cost=1, attack=1,
                              defense=2, range=1, rarity="Common", card_set="Basic"),
                   heavy_armor=0, keywords=[], effect_type=0, cipher=0, target_tax=0,
                   select_target=False, wait_for_hand_target=False, innate_abilities={},
                   choice_targets=[], trigger_count=0, suppression_trigger_count=0, custom_name_indices={})
        old = dict(type="tank", faction="Italy", kredits=2, operationcost=1, attack=1,
                   defense=2, range=1, rarity="Common", cardSet="Basic", hasGuard=0, heavyArmor=0,
                   effectType="NotAvailable", cipher=0, targetTax=0, waitForHandTarget=False,
                   innateAbilities={}, usedTriggers=[], suppressionExceptionTriggers=[])
        matches, base, keyword = evidence._legacy_fields(row, old, [], 0)
        self.assertTrue(base)
        self.assertFalse(keyword)
        self.assertFalse(matches["guard"])

    def test_optional_structured_tags_can_only_withhold_a_candidate(self):
        cards = {"card_unit_demo": dict(official=True, keywords=["Guard"], heavy_armor=2, cipher=0,
                                        unknowns=[], eligible_for_probe=True, has_local_functions=False)}
        node = {"real_name": "card_unit_demo", "attributes": ["guard", "heavyArmor1"],
                "text": "blitz shock intel2"}
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "official.json"
            path.write_text(json.dumps({"one": {"json": node}}), encoding="utf-8")
            result = evidence._check_official(cards, path)["fields"]
        self.assertEqual(result["Blitz"]["reference"], 0)
        self.assertEqual(result["Cipher"]["reference"], 0)
        self.assertEqual(result["HeavyArmor"]["differing"], ["card_unit_demo"])
        self.assertFalse(cards["card_unit_demo"]["eligible_for_probe"])


@unittest.skipUnless(inventory.STEAM.is_file() and (alignment.HOME / "BotData/cards.live.json").is_file(),
                     "local installation and KLink reference required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if inventory._build(inventory.STEAM) != evidence.BUILD:
            raise unittest.SkipTest("fixture applies only to build " + evidence.BUILD)
        cls.result = evidence.inspect_static()
        cls.rows = cls.result["cards"]
        cls.items = {item["id"]: item for item in inventory.scan()["cards"]}
        cls.reference = evidence.load_reference()
        if not cls.reference["pinned"]:
            raise unittest.SkipTest("fixture applies only to the reviewed KLink reference")

    def test_all_current_records_have_consistent_boundaries(self):
        self.assertEqual(len(self.rows), 1940)
        self.assertEqual(self.result["summary"]["status"], {"matched": 1807, "different": 32, "no_reference": 101})
        stats = self.result["no_local_functions"]
        self.assertEqual((stats["records"], stats["official"]), (198, 156))
        self.assertEqual(stats["status"], {"matched": 192, "no_reference": 6})
        self.assertEqual(len(stats["matched_fields"]), 25)
        for counter in stats["matched_fields"].values():
            self.assertEqual(counter, {"matches": 192, "compared": 192})
        for key, row in self.rows.items():
            self.assertEqual(row["sha256"], self.items[key]["sha256"])
            self.assertEqual(row["has_local_functions"], row["static_end"] < self.items[key]["size"] - 4)
            self.assertFalse(row["execution_verified"])
            self.assertFalse(row["inheritance_verified"])
        json.dumps(self.result, ensure_ascii=False)

    def test_unknowns_are_separate_from_probe_candidates(self):
        cohort = [row for row in self.rows.values() if row["eligible_for_probe"]]
        self.assertEqual((len(cohort), sum(r["official"] for r in cohort)), (87, 79))
        for row in cohort:
            self.assertTrue(row["base_match"] and row["keyword_match"] and row["reference_match"])
            self.assertFalse(row["has_local_functions"] or row["unknowns"])
            self.assertFalse(row["trigger_count"] or row["suppression_trigger_count"])
            self.assertFalse(row["has_deployment"] or row["has_destruction"])
        example = self.rows["card_unit_churchill"]
        self.assertEqual((example["keywords"], example["heavy_armor"]), (["Guard"], 1))
        self.assertTrue(example["eligible_for_probe"])
        self.assertEqual(self.rows["card_unit_m5a1_stuart_tut"]["stats"]["operation_cost"], 1)
        self.assertEqual(self.rows["card_unit_panzer_35_t_tut"]["stats"]["operation_cost"], 1)

    def test_absent_program_does_not_mean_absent_effect(self):
        checks = {
            "card_unit_22nd_guards_brigade_vet": "has_deployment",
            "card_unit_641st_rifles_vet": "has_destruction",
            "card_unit_119_grenadier_vet": "trigger_count",
            "card_unit_royal_scots": "custom_name_indices",
            "card_unit_white_guard": "innate_abilities",
        }
        for key, field in checks.items():
            self.assertTrue(self.rows[key][field])
            self.assertFalse(self.rows[key]["has_local_functions"] or self.rows[key]["eligible_for_probe"])
        self.assertEqual(self.rows["card_unit_white_guard"]["innate_abilities"], {"lethal": [0]})
        self.assertEqual(self.rows["card_unit_m24_chaffee"]["differing_fields"], ["keywords"])
        self.assertFalse(self.rows["card_unit_16th_rifles"]["keyword_match"])
        self.assertEqual(self.rows["card_unit_neutral_guard"]["status"], "no_reference")

    def test_modified_item_digest_boundary_or_reference_cannot_promote(self):
        item = self.items["card_unit_churchill"]
        body = inventory.read_record(item)
        for changed in (dict(item, steam_build="999"), dict(item, sha256="0" * 64), dict(item, cost=99)):
            with self.assertRaises(ValueError):
                evidence.parse_record(changed, body)
        invalid = body[:-4] + bytes(3) + inventory.TAG
        fake = dict(item, sha256=hashlib.sha256(invalid).hexdigest(), size=len(invalid))
        with self.assertRaises(ValueError):
            evidence.parse_record(fake, invalid)
        changed = dict(self.reference, pinned=False)
        self.assertFalse(evidence.compare_record(item, body, changed)["eligible_for_probe"])
        changed = dict(self.reference, live=dict(self.reference["live"]))
        old = deepcopy(changed["live"][item["id"]])
        old["attack"] += 1
        changed["live"][item["id"]] = old
        row = evidence.compare_record(item, body, changed)
        self.assertFalse(row["eligible_for_probe"] or row["reference_match"] or row["base_match"])
        self.assertEqual(row["differing_fields"], ["attack"])

    @unittest.skipUnless(os.getenv("KARDS_OFFICIAL_SNAPSHOT"), "optional structured official snapshot")
    def test_full_official_tags(self):
        result = evidence._check_official(deepcopy(self.rows), os.environ["KARDS_OFFICIAL_SNAPSHOT"])
        self.assertEqual((result["records"], result["veteran_static"], result["bond_static"]), (1745, 43, 1))
        self.assertEqual(len(result["fields"]), 13)
        for counts in result["fields"].values():
            self.assertEqual(counts["local"], counts["reference"])
            self.assertEqual(counts["differing"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
