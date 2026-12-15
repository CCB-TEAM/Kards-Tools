"""Invented v11 containers and an optional read-only installed-client check."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import inventory, relocation as relocation
from kards_rules import helper_evidence as he


def sample(flag=0x27, *, memory_delta=0):
    # An invented virtual call taking a nested final call as argument zero.
    expr = (b"\x45" + struct.pack("<ii", 13, 0) + b"\x1c" + struct.pack("<i", -7)
            + b"\x1fexample\0" + bytes([flag]) + b"\x16\x16\x04\x0b\x53")
    return (inventory.MARKER + b"\x01\0\0\0\0" + struct.pack("<iII", -1, 0, 0)
            + struct.pack("<II", len(expr) + 8 + memory_delta, len(expr)) + expr + bytes(12) + inventory.TAG)


def entry(body, encrypted=False, corrupt=False, method=0):
    digest = bytes(20) if corrupt else hashlib.sha1(body).digest()
    prefix = inventory.HEADER.pack(0, len(body), len(body), method, digest, int(encrypted), 0)
    return prefix + body + (bytes((-len(body)) % 16) if encrypted else b"")


def reference(body):
    return dict(size=len(body), sha256=hashlib.sha256(body).hexdigest(), sha1=hashlib.sha1(body).hexdigest(),
                profile=relocation.dependency_graph(body)["profile"])


class Installation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.manifest, listing, self.pak = inventory._paths(Path(temp.name) / "appmanifest_544810.acf")
        self.pak.parent.mkdir(parents=True)
        listing.write_text(inventory.PREFIX + "BP_CardFunctions.uexp\tdate", encoding="utf-8")
        self.baseline = reference(sample())

    def install(self, data, build=100, version=11):
        self.manifest.write_text('"appid" "544810" "installdir" "KARDS" "StateFlags" "4" '
                                 f'"buildid" "{build}" "TargetBuildID" "{build}"', encoding="utf-8")
        footer = relocation.FOOTER.pack(0x5A6F12E1, version, len(data), 5)
        self.pak.write_bytes(data + b"index" + footer + bytes(relocation.FOOTER_DISTANCE - len(footer)))

    def locate(self):
        return relocation.locate_helper(self.manifest, baseline=self.baseline)

    def test_new_build_only_accepts_unique_exact_export_then_rechecks(self):
        prefix = entry(b"unrelated").ljust(2048, b"\0")
        self.install(prefix + entry(sample()), build=101)
        with patch.object(he, "DIGEST", self.baseline["sha256"]), patch.object(he, "SIZE", len(sample())), \
                patch.object(relocation, "BASELINE", self.baseline):
            body, source = he.reviewed_export(self.manifest)
            self.assertEqual(body, sample())
            self.assertEqual(source["offset"], len(prefix) + inventory.HEADER.size)
            self.assertEqual(source["steam_build"], "101")
            self.assertTrue(source["rescanned"])
            self.install(entry(sample(0x28)), build=102)
            with self.assertRaises(ValueError):
                he.reviewed_export(self.manifest)
            self.install(entry(sample()).ljust(2048, b"\0") + entry(sample()), build=103)
            with self.assertRaises(ValueError):
                he.reviewed_export(self.manifest)

    def test_changed_build_and_shifted_plaintext_record(self):
        self.install(entry(sample()))
        previous = self.locate()
        self.assertEqual(previous["status"], "exact")
        prefix = entry(b"unrelated").ljust(2048, b"\0")
        self.install(prefix + entry(sample()), build=101)
        current = self.locate()
        self.assertEqual(current["source"]["steam_build"], "101")
        self.assertEqual(current["entry"]["offset"], len(prefix) + inventory.HEADER.size)
        self.assertEqual(current["entry"]["sha256"], previous["entry"]["sha256"])
        self.assertFalse(current["bindings_reusable"])
        with self.assertRaises(ValueError):
            relocation.read_graph(previous, self.manifest)

    def test_payload_of_flagged_entry_is_not_read(self):
        hidden = entry(sample(), encrypted=True)

        class Guard(io.BytesIO):
            def read(self, n):
                if self.tell() < len(hidden) and self.tell() + n > inventory.HEADER.size:
                    raise AssertionError("encrypted payload was touched")
                return super().read(n)

        data = hidden + entry(sample())
        headers = list(relocation._entries(Guard(data), len(data)))
        self.assertEqual([h[3] for h in headers], [1, 0])
        self.install(data)
        actual = self.locate()
        self.assertEqual(actual["counts"]["skipped_encrypted"], 1)
        self.assertEqual(actual["entry"]["offset"], len(hidden) + inventory.HEADER.size)

    def test_duplicate_or_invalid_content_is_not_selected(self):
        self.install(entry(sample()) * 2)
        duplicate = self.locate()
        self.assertEqual(duplicate["status"], "ambiguous")
        self.assertIsNone(duplicate["entry"])
        forged = bytearray(entry(sample()))
        forged[-10] ^= 1
        self.install(forged)
        invalid = self.locate()
        self.assertEqual(invalid["status"], "invalid")
        self.assertIsNone(invalid["entry"])
        self.assertEqual(invalid["candidates"], [])

    def test_changed_content_only_permits_explicit_diagnostics(self):
        self.install(entry(sample(0x28)), build=102)
        result = self.locate()
        self.assertEqual(result["status"], "diagnostic_only")
        self.assertEqual(result["candidates"][0]["distance"], 0)
        self.assertIsNone(result["entry"])
        with self.assertRaises(ValueError):
            relocation.read_graph(result, self.manifest)
        graph = relocation.read_graph(result, self.manifest, candidate=0)
        self.assertFalse(graph["bindings_reusable"])
        self.assertEqual(graph["status"], "diagnostic_only")
        self.assertNotEqual(graph["sha256"], self.baseline["sha256"])

    def test_unsupported_header_and_footer_stop_the_walk(self):
        for data, version in ((entry(sample(), method=1), 11), (entry(sample()), 12),
                              (entry(sample())[:-1], 11), (bytes(150), 11)):
            with self.subTest(size=len(data), version=version):
                self.install(data, version=version)
                with self.assertRaises(ValueError):
                    self.locate()


class Graph(unittest.TestCase):
    def test_nested_calls_are_distinct_and_strings_not_exported(self):
        graph = relocation.dependency_graph(sample())
        self.assertNotIn("example", json.dumps(graph))
        outer, inner = graph["routines"][0]["sites"]
        self.assertEqual((outer["target"], inner["target"]), ("45/name/13", "1c/import/-7"))
        self.assertEqual((inner["parent_site"], inner["parent_argument"]), (outer["site"], 0))
        self.assertEqual(inner["args"][0]["type"], "str")
        self.assertIs(inner["args"][1]["value"], True)
        self.assertEqual(graph["summary"]["nested_argument"], 1)

    def test_changed_parameter_propagates_to_parent_fingerprint(self):
        before = relocation.dependency_graph(sample())
        after = relocation.dependency_graph(sample(0x28))
        changes = relocation.compare_graphs(before, after)
        self.assertFalse(changes["same_record"] or changes["bindings_reusable"])
        self.assertEqual(changes["unresolved_after"], [3])
        diff, = changes["same_slot_diagnostics"]
        self.assertTrue(diff["sites_changed"] and diff["code_changed"])
        self.assertFalse(diff["signature_changed"])
        self.assertEqual((diff["unmatched_before"], diff["unmatched_after"]), (2, 2))

    def test_moved_duplicate_and_incomplete_routines(self):
        graph = relocation.dependency_graph(sample())
        moved = deepcopy(graph)
        moved["sha256"] = "0" * 64
        moved["routines"][0]["index"] = 7
        self.assertEqual(relocation.compare_graphs(graph, moved)["moved"], [{"before": 3, "after": 7}])
        moved["routines"].extend(graph["routines"])
        duplicate = relocation.compare_graphs(graph, moved)
        self.assertEqual(duplicate["same_contents"], 0)
        self.assertEqual(duplicate["unresolved_after"], [3, 7])
        failed = relocation.dependency_graph(sample(memory_delta=1))
        self.assertEqual(failed["profile"]["decoded"], 0)
        self.assertEqual(relocation.compare_graphs(failed, failed)["unresolved_after"], [3])


@unittest.skipUnless(inventory.STEAM.is_file(), "local Steam installation required")
class Installed(unittest.TestCase):
    def test_current_build_finds_one_exact_record_and_handles_a_stale_digest(self):
        if inventory._build(inventory.STEAM) != relocation.helper_evidence.BUILD:
            self.skipTest("fixture applies only to the reviewed build")
        current = relocation.locate_helper()
        self.assertEqual(current["status"], "exact")
        self.assertEqual(current["entry"]["offset"], relocation.helper_evidence.OFFSET)
        self.assertEqual(current["counts"], dict(plaintext=24123, skipped_encrypted=14089, invalid_matches=0))
        graph = relocation.read_graph(current)
        self.assertEqual(graph["profile"], dict(relocation.BASELINE["profile"], decoded=300))
        self.assertEqual(graph["summary"]["dispatch_links"], 10)
        self.assertEqual(graph["summary"]["local_bindings"], 300)
        self.assertEqual(graph["summary"]["local_links"], 969)
        actual = {(r["index"], s["pc"], s.get("local_routine")) for r in graph["routines"] for s in r["sites"]}
        self.assertTrue({(291, 41, 42), (237, 41, 42), (51, 251, 16)} <= actual)
        self.assertEqual(graph["summary"]["distinct_targets"], 648)
        self.assertEqual(graph["summary"]["nested_expression"], 3540)
        self.assertEqual(relocation.compare_graphs(graph, graph)["same_contents"], 300)
        self.assertEqual(relocation._reverse_dispatch(graph, [99]),
                         [12, 103, 175, 177, 179, 235, 257, 258, 262, 276, 295])
        stale = relocation.locate_helper(baseline=dict(relocation.BASELINE, sha256="0" * 64))
        self.assertEqual(stale["status"], "diagnostic_only")
        self.assertIsNone(stale["entry"])
        self.assertEqual(len(stale["candidates"]), 4)
        self.assertEqual(stale["candidates"][0]["sha256"], graph["sha256"])
        self.assertFalse(any(c["bindings_reusable"] for c in stale["candidates"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
