"""Synthetic, local Steam files and public responses. No connection to a game service."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import catalog, catalog_update as update, inventory


def node(i):
    card = dict(real_name=f"card_event_test_{i}", id=f"test_{i}", import_id=f"i{i}",
                type="order", faction="USA", kredits=1, set="Base", reserved=False,
                title={"zh-Hans": "测试", "en-EN": "TEST"}, text={"zh-Hans": "discard_raw"})
    return {"json": card, "cardId": card["id"], "importId": card["import_id"]}


def page(nodes, total=None, more=False):
    return {"pageInfo": dict(count=len(nodes) if total is None else total, hasNextPage=more),
            "edges": [{"node": item} for item in nodes]}


def record(name, unit=False):
    def string(text):
        return struct.pack("<i", len(text)+1) + text.encode() + b"\0"
    properties = struct.pack("<BBi", 2, 5, 1)
    if unit:
        properties = struct.pack("<BiiiBi", 6, 3, 2, 1, 5, 1)
        properties += string("card_test") + string(name + "_text") + string("field")
        properties += struct.pack("<i", 4) + bytes([2, 1, 1, 0])
    body = (inventory.MARKER + bytes(12) + string("card_test") + string(name + "_title")
            + string("TEST") + properties + bytes(16) + inventory.TAG)
    sha = hashlib.sha1(body).digest()
    return inventory.HEADER.pack(0, len(body), len(body), 0, sha, 0, 0) + body


class CatalogUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.manifest, self.listing, self.pak = inventory._paths(root / "steamapps/appmanifest_544810.acf")
        self.pak.parent.mkdir(parents=True)
        self.manifest.write_text('"appid" "544810" "installdir" "KARDS" "StateFlags" "4" '
                                 '"buildid" "27198077" "TargetBuildID" "27198077" '
                                 '"LastOwner" "PRIVATE_LOCAL_VALUE"', encoding="utf-8")
        self.directory = root / "catalog"
        self.directory.mkdir()
        self.target = self.directory / "27198077.json"
        self.previous = self.directory / "27198076.json"
        self.previous.write_bytes(b"existing")
        self.main = root / "kards-cards.json"
        self.main.write_bytes(b"untouched")
        self.install(2)
        self.opener = self.enterContext(patch.object(update.urllib.request, "build_opener"))
        self.request = self.opener.return_value.open
        self.respond(page([node(0)]))

    def install(self, count):
        names = [node(i)["json"]["real_name"] for i in range(count)]
        self.listing.write_text("\n".join(inventory.PREFIX + name + suffix + "\tdate"
                                         for name in names for suffix in (".uasset", ".uexp")), encoding="utf-8")
        self.pak.write_bytes(b"prefix" + b"".join(record(name) for name in names))

    def respond(self, *pages):
        self.request.return_value.__enter__.return_value.read.side_effect = [
            json.dumps({"data": {"cards": p}}).encode() for p in pages]

    def run_update(self, **kwargs):
        result = update.ensure_catalog(self.manifest, directory=self.directory, **kwargs)
        self.assertEqual(self.previous.read_bytes(), b"existing")
        self.assertEqual(self.main.read_bytes(), b"untouched")
        self.assertNotIn("PRIVATE_LOCAL_VALUE", json.dumps(result))
        self.assertNotIn("discard_raw", json.dumps(result))
        return result

    def test_offline_or_present_or_corrupted_never_contacts_website(self):
        for options in ({}, {"online": 1}, {"online": "true"}):
            self.assertEqual(self.run_update(**options)["status"], "offline")
        self.assertFalse(self.target.exists())
        catalog.save_snapshot(catalog.snapshot([node(0)], "27198077", observed="test"), self.target)
        old = self.target.read_bytes()
        self.assertEqual(self.run_update(online=True)["status"], "present")
        self.assertEqual(self.target.read_bytes(), old)
        self.target.write_bytes(b"broken")
        self.assertEqual(self.run_update(online=True)["status"], "rejected")
        self.assertEqual(self.target.read_bytes(), b"broken")
        self.request.assert_not_called()

    def test_two_pages_static_checks_and_create_once(self):
        self.install(102)  # An additional client-only variant is allowed.
        first = [node(i) for i in range(100)]
        first[1]["json"] = json.dumps(first[1]["json"])
        self.respond(page(first, 101, True), page([node(100)], 101))
        result = self.run_update(online=True, timeout=3)
        self.assertEqual((result["status"], result["total"], result["matched"]), ("added", 101, 101))
        self.assertTrue(result["ok"] and result["added"])
        self.assertEqual(self.request.call_count, 2)
        for offset, call in zip((0, 100), self.request.call_args_list):
            request = call.args[0]
            self.assertEqual(call.kwargs, {"timeout": 3})
            self.assertEqual(request.full_url, "https://herokuapi.kards.com/graphql")
            self.assertEqual(json.loads(request.data), {"query": update.QUERY, "variables": {"offset": offset}})
            self.assertNotIn("PRIVATE_LOCAL_VALUE", str(request.headers) + str(request.data))
            self.assertFalse({"authorization", "cookie"} & {k.lower() for k in request.headers})
            self.assertNotIn("image", update.QUERY)
            self.assertNotIn("mutation", update.QUERY)
        self.assertNotIn("discard_raw", self.target.read_text("utf-8"))
        self.assertEqual(len(catalog.load_snapshot("27198077", self.target)["cards"]), 101)
        self.assertEqual(self.run_update(online=True)["status"], "present")
        self.assertEqual(self.request.call_count, 2)
        self.assertCountEqual(self.directory.iterdir(), [self.target, self.previous])

    def test_conflicts_and_missing_card_keep_only_diagnostic(self):
        changed = node(0)
        changed["json"]["kredits"] = 4
        self.respond(page([changed, node(1), node(2)]))
        result = self.run_update(online=True)
        self.assertFalse(result["ok"] or result["added"])
        self.assertEqual((result["status"], result["matched"], result["total"]), ("rejected", 1, 3))
        self.assertEqual(result["issues"], [
            {"id": "card_event_test_0", "fields": ["cost"], "status": "conflict"},
            {"id": "card_event_test_2", "fields": [], "status": "missing"}])
        self.assertEqual(list(self.directory.iterdir()), [self.previous])

    def test_all_unit_attributes_are_required_and_compared(self):
        unit = node(0)
        raw = unit["json"]
        self.pak.write_bytes(record(raw["real_name"], unit=True))
        raw.update(type="infantry", attack=3, defense=2, operationCost=4, exile="Britain")
        for field in ("attack", "defense", "operationCost", "kredits"):
            raw[field] += 1
            self.respond(page([unit]))
            result = self.run_update(online=True)
            self.assertEqual(result["status"], "rejected")
            self.assertEqual(result["issues"][0]["status"], "conflict")
            raw[field] -= 1
        self.respond(page([unit]))
        self.assertEqual(self.run_update(online=True)["status"], "added")
        saved = catalog.load_snapshot("27198077", self.target)["cards"][0]
        self.assertEqual((saved["attack"], saved["defense"], saved["operation_cost"]), (3, 2, 4))

    def test_rejects_short_pages_changed_counts_duplicates_and_invalid_values(self):
        bad_unit = node(0)
        bad_unit["json"]["type"] = "tank"
        boolean = node(0)
        boolean["json"]["kredits"] = True
        repeated = node(1)
        repeated["json"]["import_id"] = repeated["importId"] = node(0)["importId"]
        invalid = [page([], 0), page([node(0)], 1, True), page([node(0)], 101, True),
                   page([node(0), node(0)]), page([node(0), repeated]), page([boolean]),
                   page([bad_unit]), page([node(0)], True), page([node(0)], 10001)]
        for data in invalid:
            with self.subTest(info=data["pageInfo"]):
                self.respond(data)
                self.assertEqual(self.run_update(online=True)["status"], "rejected")
                self.assertFalse(self.target.exists())
        self.respond(page([node(i) for i in range(100)], 101, True), page([node(100)], 102))
        self.assertIn("变化", self.run_update(online=True)["reason"])
        self.assertFalse(self.target.exists())

    def test_bounded_retry_and_no_error_body_in_status(self):
        self.request.side_effect = TimeoutError("PRIVATE_LOCAL_VALUE")
        self.assertEqual(self.run_update(online=True)["status"], "error")
        self.assertEqual(self.request.call_count, 2)
        self.request.side_effect = None
        read = self.request.return_value.__enter__.return_value.read
        read.side_effect = [b'{"errors":["PRIVATE_LOCAL_VALUE"]}', b"x" * (update.MAX_PAGE + 1)]
        for _ in range(2):
            self.assertEqual(self.run_update(online=True)["status"], "rejected")
        self.assertFalse(self.target.exists())

    def test_guards_and_interrupted_install(self):
        for kwargs in ({"cancelled": lambda: True}, {"timeout": 0}):
            self.assertFalse(self.run_update(online=True, **kwargs)["ok"])
        result = update.ensure_catalog(self.manifest, online=True, directory=self.listing.parent)
        self.assertFalse(result["ok"])
        self.manifest.write_text(self.manifest.read_text().replace("27198077", "27198078", 1))
        self.assertFalse(self.run_update(online=True)["ok"])
        self.request.assert_not_called()

    def test_install_changed_or_cancelled_between_query_and_publish(self):
        def change(*_):
            self.pak.write_bytes(self.pak.read_bytes() + b"changed")
            return page([node(0)])
        with patch.object(update, "_fetch", side_effect=change):
            self.assertIn("变化", self.run_update(online=True)["reason"])
        cancelled = lambda: self.request.called
        self.assertIn("暂停", self.run_update(online=True, cancelled=cancelled)["reason"])
        self.assertEqual(list(self.directory.iterdir()), [self.previous])

    def test_simultaneous_publish_does_not_overwrite(self):
        link = update.os.link
        def race(staged, target):
            self.target.write_bytes(b"another writer")
            return link(staged, target)
        with patch.object(update.os, "link", side_effect=race):
            self.assertEqual(self.run_update(online=True)["status"], "error")
        self.assertEqual(self.target.read_bytes(), b"another writer")
        self.assertCountEqual(self.directory.iterdir(), [self.previous, self.target])


if __name__ == "__main__":
    unittest.main()
