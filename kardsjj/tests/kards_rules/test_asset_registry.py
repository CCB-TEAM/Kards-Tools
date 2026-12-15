"""Test public registry metadata, anonymous keys and independent identity conflicts."""
from collections import Counter
from copy import deepcopy
import hashlib
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import asset_registry as registry, inventory
from kards_rules.bytecode import decode


def string(value):
    encoded = value.encode() + b"\0"
    return struct.pack("<I", len(encoded)) + encoded


class StructuredIdentity(unittest.TestCase):
    def test_numbered_primary_assets_are_reconstructed(self):
        archive = registry._Archive(struct.pack("<II", 0x80000001, 45))
        archive.names = ["None", "card_event_example"]
        self.assertEqual(archive.name(), "card_event_example_44")
        with self.assertRaises(ValueError):
            archive.take(1)

    def test_archive_unknown_version_and_truncation_are_rejected(self):
        for body in (registry.MAGIC[:12], registry.MAGIC + struct.pack("<II", 22, 1),
                     registry.MAGIC + struct.pack("<III", 21, 1, 2**30)):
            with self.assertRaises(ValueError):
                registry._Archive(body).records()

    def test_namespace_and_guid_require_valid_lengths(self):
        key = "A" * 32
        for namespace, flags in (("card_test", 0), ("", 0), ("", 8)):
            field = struct.pack("<IB", flags, 0) + string(namespace) + string(key) + string("DEMO")
            body = inventory.MARKER + field + bytes(12)
            self.assertEqual([v for v, _ in registry._titles(body)], [(namespace, key, "DEMO")])
            bad = body.replace(string(key), struct.pack("<I", 31) + key.encode() + b"\0")
            self.assertEqual(list(registry._titles(bad)), [])
        localized = registry._title(r'''NSLOCTEXT("", "ABC", "DEMO\'S CARD")''')
        self.assertEqual(localized, ("", "ABC", "DEMO'S CARD"))

    def test_unkeyed_text_is_diagnostic_only(self):
        key = registry._title('INVTEXT("DEMO")')
        body = inventory.MARKER + struct.pack("<IbI", 2, -1, 1) + string("DEMO") + bytes(12)
        self.assertEqual(next(registry._titles(body))[0], key)
        row = {"id": "card_event_sample"}
        registry._link(row, key, [(key, {"offset": 1}, 1)], True)
        self.assertEqual(row["status"], "invariant_only")
        self.assertIsNone(row["offset"])
        with self.assertRaises(ValueError):
            registry.read_record(row)

    def test_key_collisions_and_wrong_embedded_id_are_rejected(self):
        title = ("card_test", "card_unit_demo_title", "DEMO")
        hit = (title, {"offset": 31}, 1)
        for name, hits, unique in (("card_unit_other", [hit], True),
                                   ("card_unit_demo", [hit, hit], True),
                                   ("card_unit_demo", [hit], False),
                                   ("card_unit_demo", [(title, {}, 2)], True),
                                   ("card_unit_demo", [(("card_test", title[1], "OTHER"), {}, 1)], True)):
            row = {"id": name}
            registry._link(row, title, hits, unique)
            self.assertEqual(row["status"], "conflict")
            self.assertIsNone(row["sha256"])
        matched = {"id": "card_unit_demo"}
        registry._link(matched, title, [hit], True)
        self.assertEqual((matched["status"], matched["offset"]), ("matched", 31))

    def test_existing_conflicts_are_never_promoted_and_mixed_sources_fail_closed(self):
        source = dict(steam_build="77", manifest_sha256="a" * 64, pak_size=400)
        name = "card_event_example"
        package = registry.ROOT + name
        item = dict(id=name, asset=registry._manifest_asset(package), status="conflict")
        base = dict(source=source, cards=[item], summary={"verified_candidates": 0}, catalog={})
        evidence = dict(source=source, cards={name: dict(status="matched", identity_kind="guid", asset=package)},
                        summary={}, registry={}, invalid_plaintext_candidates=0)
        with patch.object(registry, "inspect_registry", return_value=evidence), \
             patch.object(registry, "_source", return_value=(None, None, source)):
            merged = registry.augment(base)
            self.assertEqual(merged["cards"], [item])
            with self.assertRaises(ValueError):
                registry.augment(merged)
            for bad in (dict(base, cards=[]), dict(base, cards=[item, item]),
                        dict(base, source=dict(source, steam_build="78")),
                        dict(base, source=dict(source, manifest_sha256="b" * 64)),
                        dict(base, cards=[dict(item, asset="other.uasset")])):
                with self.assertRaises(ValueError):
                    registry.augment(bad)


@unittest.skipUnless(inventory.STEAM.is_file(), "local Steam installation required")
class Installed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if inventory._build(inventory.STEAM) != "27198077":
            raise unittest.SkipTest("fixture applies only to the reviewed build")
        cls.result = registry.inspect_registry()
        cls.rows = cls.result["cards"]

    def test_registration_pairs_agree_with_parent_and_identifier(self):
        source, meta = self.result["source"], self.result["registry"]
        self.assertEqual(source["sha256"], "23a1aa63c5619048e5234b05541d4b7e4dcdd23173fac8b913f09f9e3054e1a3")
        self.assertEqual((meta["assets"], meta["names"]), (17196, 32287))
        self.assertEqual(meta["helper"]["parent_class"], "/Script/kards.CardFunctionsStub")
        self.assertEqual(source["skipped_encrypted"], 14089)
        self.assertEqual(self.result["invalid_plaintext_candidates"], 0)
        self.assertEqual(len(self.rows), 2120)
        for name, row in self.rows.items():
            self.assertTrue(row["parent_verified"] and row["native_direct_parent"])
            self.assertEqual(row["parent_class"], "/Script/kards.BaseCardObject")
            self.assertEqual(row["generated_class"], row["asset"] + "." + name + "_C")
            self.assertFalse(row["execution_verified"])

    def test_invariant_and_swapped_titles_stay_unbound(self):
        self.assertEqual(self.result["summary"]["status"], {"matched": 2115, "conflict": 2, "invariant_only": 3})
        conflicts = {k for k, v in self.rows.items() if v["status"] == "conflict"}
        self.assertEqual(conflicts, {"card_event_storm4_cyclone2", "card_event_storm4_cyclone3"})
        for row in self.rows.values():
            if row["status"] != "matched":
                self.assertIsNone(row["offset"])
                with self.assertRaises(ValueError):
                    registry.read_record(row)

    def test_all_new_guid_matches_have_valid_record_hashes_and_functions(self):
        count = Counter()
        for row in self.rows.values():
            if row["identity_kind"] != "guid":
                continue
            body = registry.read_record(row)
            self.assertEqual(hashlib.sha256(body).hexdigest(), row["sha256"])
            routines = decode(body)
            self.assertEqual(bool(routines), row["has_local_functions"])
            self.assertFalse(any(fn.issue for fn in routines.values()))
            count.update(records=1, programs=bool(routines), segments=len(routines))
        self.assertEqual(count, {"records": 177, "programs": 61, "segments": 215})

    def test_augmented_inventory_keeps_original_catalog_and_quarantines_swaps(self):
        original = inventory.scan()
        untouched = deepcopy(original)
        with patch.object(registry, "inspect_registry", return_value=self.result):
            result = registry.augment(original)
        self.assertEqual(original, untouched)
        self.assertEqual(result["catalog"], original["catalog"])
        self.assertIsNot(result["catalog"], original["catalog"])
        self.assertEqual(result["inventory_summary"], original["summary"])
        self.assertEqual(result["summary"], dict(total=2120, matched=2115, missing=3, conflict=2,
                                                extracted=2115, verified_candidates=2117))
        self.assertEqual(result["registry"]["summary"], self.result["summary"])
        self.assertEqual(result["registry"]["supplemental"],
                         dict(added=177, with_local_functions=61, quarantined=2,
                              base_fields_status=dict(read=127, partial=19, unknown_layout=31),
                              uncertain_fields=dict(cost=31, defense=2, kind=29, operation_cost=19)))
        added = []
        for before, after in zip(original["cards"], result["cards"], strict=True):
            self.assertIsNot(before, after)
            self.assertEqual((before["id"], before["asset"]), (after["id"], after["asset"]))
            if after.get("record_source") == "registry":
                self.assertEqual(before["status"], "missing")
                self.assertEqual(after["category"], "client_only")
                self.assertEqual(after["status"], "matched")
                self.assertNotIn("reason", after)
                self.assertTrue(after["title"])
                self.assertFalse(after["execution_verified"])
                for key in after["uncertain_fields"]:
                    self.assertIsNone(after.get(key))
                self.assertEqual(hashlib.sha256(registry.read_record(after)).hexdigest(), after["sha256"])
                added.append(after)
            elif after["status"] == "matched":
                self.assertEqual({k: v for k, v in after.items() if k not in registry.PARENT_FIELDS}, before)
                for key in registry.PARENT_FIELDS:
                    self.assertEqual(after[key], self.rows[after["id"]][key])
                self.assertEqual(after["identity_kind"], "named")
            else:
                self.assertEqual(after["category"], "client_only")
                for key in ("offset", "size", "sha256", "cost", "title", "kind"):
                    self.assertIsNone(after[key])
                with self.assertRaises(ValueError):
                    registry.read_record(after)
        self.assertEqual(len(added), 177)
        # Replacing every path and identifier together must not bypass the GUID binding.
        spoof = dict(added[0])
        for key in ("id", "asset", "registry_asset", "generated_class"):
            spoof[key] = added[1][key]
        for different in (spoof, dict(added[0], asset=added[1]["asset"]),
                          dict(added[0], identity_kind="named")):
            with self.assertRaises(ValueError):
                registry.read_record(different)

    def test_no_local_function_is_not_the_registry_data_only_flag(self):
        summary = self.result["summary"]
        self.assertEqual((summary["named_no_local"], summary["named_no_local_data_only"]), (198, 195))
        self.assertEqual(set(summary["named_no_local_nondata_ids"]),
                         {"card_unit_119_grenadier_vet", "card_unit_269th_rifles_vet", "card_unit_35_grenadier_vet"})
        originals = inventory.scan()["cards"]
        for item in originals:
            if item.get("official_id"):
                label = self.rows[item["id"]]
                self.assertEqual((label["status"], label["sha256"]), ("matched", item["sha256"]))
        item = self.rows["card_event_code_talkers"]
        for different in (dict(item, steam_build="1"), dict(item, title_digest="0" * 64),
                          dict(item, sha256="0" * 64), dict(item, id="card_event_other")):
            with self.assertRaises(ValueError):
                registry.read_record(different)


if __name__ == "__main__":
    unittest.main(verbosity=2)
