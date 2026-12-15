"""Client tests use invented card constants. Real records stay in their own installation."""
from pathlib import Path
import hashlib
import json
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import catalog, inventory as inv


def string(text, wide=False):
    raw = (text + "\0").encode("utf-16-le" if wide else "utf-8")
    return struct.pack("<i", -len(raw) // 2 if wide else len(raw)) + raw


def sample(name, *, nation=5, kind=2, cost=7, stats=(), title="TEST", suffix="_title",
           flags=0, method=0, corrupt=False, op=None):
    tail = b""
    if op is not None:
        tail = string("card_test") + string(name + "_text") + string("ignored by numeric layout")
        tail += (struct.pack("<i", op) if op else b"") + bytes([2, 1, 1, 0])
    payload = (inv.MARKER + bytes(12) + string("card_test") + string(name + suffix)
               + string(title, wide=not title.isascii()) + bytes([kind])
               + b"".join(struct.pack("<i", n) for n in stats)
               + struct.pack("<Bi", nation, cost) + tail + bytes(16) + inv.TAG)
    sha = bytes(20) if corrupt else hashlib.sha1(payload).digest()
    return inv.HEADER.pack(0, len(payload), len(payload), method, sha, flags, 0) + payload


class Installation(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest, self.listing, self.pak = inv._paths(self.root / "appmanifest_544810.acf")
        self.pak.parent.mkdir(parents=True)
        self.manifest.write_text('"appid" "544810" "installdir" "KARDS" "StateFlags" "4" '
                                 '"buildid" "100" "TargetBuildID" "100"', encoding="utf-8")
        self.cache = self.root / "cache.json"
        self.card = "card_event_abc"
        self.other = "card_unit_def"

    def setup_files(self, names, *records):
        self.listing.write_text("\n".join(inv.PREFIX + name + ext + "\tdate" for name in names
                                          for ext in (".uasset", ".uexp")), encoding="utf-8")
        self.pak.write_bytes(b"prefix" + b"".join(records))

    def test_costs_layouts_identity_and_no_cache_writes(self):
        third = "card_unit_third"
        self.setup_files([self.card, self.other, third],
                         sample(self.card, suffix="-title", title="测试"),
                         sample(self.other, kind=6, stats=[2, 3, 1], cost=1, op=4),
                         sample(third, kind=3, stats=[2, 1], cost=0, op=0))
        data = inv.scan(self.manifest)
        self.assertEqual(data["summary"]["matched"], 3)
        self.assertFalse(data["catalog"]["available"])
        first, second, last = data["cards"]
        self.assertEqual((first["title"], first["cost"]), ("测试", 7))
        self.assertEqual((second["attack"], second["defense"], second["cost"]), (2, 3, 1))
        self.assertEqual((last["attack"], last["defense"], last["cost"]), (0, 2, 0))
        self.assertEqual((second["range"], second["operation_cost"], last["operation_cost"]), (1, 4, 0))
        self.assertTrue(inv.read_record(first, self.manifest).endswith(inv.TAG))
        with self.assertRaises(ValueError):
            inv.read_record(dict(second, attack=4), self.manifest)
        self.assertFalse(self.cache.exists())

    def test_corruption_and_duplicates_are_isolated(self):
        names = [self.card, self.other, "card_ex", "card_encrypted", "card_compressed", "card_nokey"]
        self.setup_files(names, sample(self.card), sample(self.other, corrupt=True),
                         sample("card_ex"), sample("card_ex"),
                         sample("card_encrypted", flags=1), sample("card_compressed", method=1))
        result = inv.scan(self.manifest)
        counts = result["summary"]
        self.assertEqual((counts["matched"], counts["conflict"], counts["missing"]), (1, 2, 3))
        self.assertEqual(counts["matched"] + counts["conflict"] + counts["missing"], counts["total"])
        for card in result["cards"]:
            if card["status"] != "matched":
                with self.assertRaises(ValueError):
                    inv.read_record(card, self.manifest)

    def test_cold_warm_force_and_changed_content(self):
        self.setup_files([self.card], sample(self.card))
        scan = lambda **kw: inv.scan(self.manifest, cache=self.cache, **kw)
        cold = scan()
        self.assertNotIn("TEST", self.cache.read_text())
        with patch.object(inv, "_discover", wraps=inv._discover) as called:
            self.assertEqual(scan(), cold)
            called.assert_not_called()
            self.assertEqual(scan(refresh=True), cold)
            called.assert_called_once()
        self.pak.write_bytes(b"new-offset" + sample(self.card, cost=5))
        self.assertEqual(scan()["cards"][0]["cost"], 5)
        with self.assertRaises(ValueError):
            inv.read_record(cold["cards"][0], self.manifest)

    def test_invalid_cache_or_stale_version(self):
        self.setup_files([self.card], sample(self.card))
        self.cache.write_text("do not overwrite", encoding="utf-8")
        result = inv.scan(self.manifest, cache=self.cache)
        self.assertEqual(self.cache.read_text(), "do not overwrite")
        with self.assertRaises(ValueError):
            inv.scan(self.manifest, cache=self.pak)
        self.manifest.write_text(self.manifest.read_text().replace('"100"', '"101"'))
        with self.assertRaises(ValueError):
            inv.read_record(result["cards"][0], self.manifest)
        self.manifest.write_text(self.manifest.read_text().replace('"101"', '"102"', 1))
        with self.assertRaises(ValueError):
            inv.scan(self.manifest)

    def test_cache_never_reuses_older_build_even_if_package_unchanged(self):
        self.setup_files([self.card], sample(self.card))
        old = inv.scan(self.manifest, cache=self.cache)
        self.manifest.write_text(self.manifest.read_text().replace('"100"', '"101"'))
        with patch.object(inv, "_discover", wraps=inv._discover) as discovered:
            new = inv.scan(self.manifest, cache=self.cache)
            discovered.assert_called_once()
        self.assertEqual(new["source"]["steam_build"], "101")
        self.assertFalse(new["catalog"]["available"])
        with self.assertRaises(ValueError):
            inv.read_record(old["cards"][0], self.manifest)
        self.assertTrue(inv.read_record(new["cards"][0], self.manifest))

    def test_missing_export_and_duplicate_manifest_rows(self):
        self.setup_files([self.card, self.other, self.other, "card_missing"],
                         sample(self.card), sample(self.other), sample("card_missing"))
        self.listing.write_text(self.listing.read_text().replace("card_missing.uexp", "gone.uexp"))
        data = inv.scan(self.manifest)
        counts = data["summary"]
        self.assertEqual((counts["total"], counts["matched"], counts["conflict"], counts["missing"]),
                         (4, 1, 2, 1))
    def test_no_useful_output_is_not_success(self):
        self.setup_files([self.card], sample(self.card, corrupt=True))
        with self.assertRaises(ValueError):
            inv.scan(self.manifest)

    def test_catalog_identity_is_separate_from_manifest(self):
        self.setup_files([self.card, self.other], sample(self.card), sample(self.other))
        path = self.root / "official.json"
        row = dict(id="abc", import_id="Xa", real_name=self.card, type="order",
                   faction="USA", kredits=8, title={"zh-Hans": "测试", "en-EN": "TEST"},
                   set="test_set", reserved=False, text="not part of a snapshot")
        node = dict(cardId="abc", importId="Xa", json=row)
        snapshot = catalog.snapshot([node], "100", observed="test")
        catalog.save_snapshot(snapshot, path)
        self.assertNotIn(row["text"], path.read_text("utf-8"))
        data = inv.scan(self.manifest, catalog=path)
        self.assertEqual((data["catalog"]["total"], data["summary"]["total"]), (1, 2))
        self.assertEqual(data["catalog"]["issues"][0]["fields"], ["cost"])
        self.assertEqual(data["cards"][0]["status"], "conflict")
        self.assertEqual(data["cards"][1]["status"], "matched")
        with self.assertRaises(ValueError):
            catalog.snapshot([node, node], "100", observed="test")
        with self.assertRaises(ValueError):
            catalog.load_snapshot("101", path)
        with self.assertRaises(FileExistsError):
            catalog.save_snapshot(snapshot, path)


@unittest.skipUnless(inv.STEAM.is_file(), "local Steam installation required")
class LocalClient(unittest.TestCase):
    def test_current_installation(self):
        if inv._build(inv.STEAM) != "27198077":
            self.skipTest("fixture applies only to build 27198077")
        data = inv.scan()
        json.dumps(data, ensure_ascii=False)
        manifest = data["summary"]
        self.assertEqual(manifest["total"], 2120)
        self.assertEqual(sum(manifest[k] for k in ("matched", "missing", "conflict")), 2120)
        self.assertGreaterEqual(manifest["extracted"], 1940)
        self.assertEqual(data["catalog"]["matched"], 1745)
        self.assertEqual(data["catalog"]["issues"], [])
        self.assertEqual(data["catalog"]["matched_fields"], {
            "title": 1745, "kind": 1745, "cost": 1745, "faction": 1745, "attack": 1017,
            "defense": 1017, "operation_cost": 1017,
        })
        self.assertEqual(data["catalog"]["total"], sum(data["catalog"]["categories"].values()))
        cards = {card["id"]: card for card in data["cards"]}
        for name, title, cost, size in (("code_talkers", "密码通信兵", 8, 12761),
                                        ("minority_recruits", "小国成员", 10, 5213)):
            item = cards["card_event_" + name]
            body = inv.read_record(item)
            self.assertEqual((item["title_zh"], item["cost"], len(body)), (title, cost, size))
            self.assertEqual(hashlib.sha256(body).hexdigest(), item["sha256"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
