"""No account, network, installed game or real DLL is required by these checks."""
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import sources


def put(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def canonical(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class SourceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.manifest = root / "steamapps/appmanifest_544810.acf"
        self.install()
        game = self.manifest.parent / "common/KARDS"
        self.listing = put(game / "Manifest_UFSFiles_Win64.txt",
                           b"kards/Content/Blueprints/Cards/Test/card_event_test.uasset\t2026\n")
        self.pak = put(game / "kards/Content/Paks/kards-Windows.pak", bytes(260000))
        self.home = root / "offline"
        self.data = self.home / "BotData"
        self.lock = dict(repository="https://github.com/Xuewu-awa/KLink-bot.git",
                         commit=sources.PINS["KLink-bot"], data={})
        for name in sources.DATA:
            put(self.data / name, name.encode())
            self.lock["data"][name] = sha256(name.encode()).hexdigest()
        self.lock_path = put(self.data / "upstream.lock.json", json.dumps(self.lock).encode())
        self.dll = put(self.home / "Trial/bin/Release/net10.0/KLink.Bot.dll", b"inert")
        self.cs = put(self.home / "KLink.Bot/Core.cs", b"// core")
        self.trial = put(self.home / "Trial/Program.cs", b"// trial")
        put(self.home / "Directory.Build.props", b"test")
        driver = root / "driver"
        self.probe = put(driver / "kernel/Program.cs", b"// local")
        put(driver / "kernel_bridge.py", b"# local")
        pins = {"klink.lock": canonical(self.lock), "klink.dll": sha256(b"inert").hexdigest(),
                "klink.core": canonical({"KLink.Bot/Core.cs": sha256(b"// core").hexdigest()})}
        catalog = root / "catalog"
        key = dict(steam_build="100", manifest_sha256=sha256(self.listing.read_bytes()).hexdigest(),
                   pak_size=self.pak.stat().st_size)
        put(catalog / "100.offsets.json", json.dumps({"key": key}).encode())
        self.enterContext(patch.multiple(sources, REVIEWED=pins, CATALOG_DIR=catalog, DRIVER=driver))
        self.enterContext(patch.object(sources, "load_snapshot", side_effect=lambda build: {
            "available": build == "100", "sha256": "test"}))

    def install(self, build="100", target=None):
        text = (f'"appid" "544810" "installdir" "KARDS" "buildid" "{build}" '
                f'"TargetBuildID" "{target or build}" "StateFlags" "4" "LastOwner" "private-id"')
        put(self.manifest, text.encode())

    def check(self, **kwargs):
        return sources.check_sources(self.manifest, self.home, **kwargs)

    def test_default_offline_no_side_effects_or_personal_data(self):
        root = self.home.parent
        def files():
            return {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}
        initial = files()
        with patch.object(sources.urllib.request, "build_opener") as open_network:
            first = self.check()
            self.assertTrue(first["local_ok"])
            self.assertEqual(first["klink"]["data_verified"], 6)
            self.assertEqual(first, self.check(previous=first))
            self.assertNotIn("private-id", json.dumps(first))
            self.assertEqual(self.check(online="false"), first)
            open_network.assert_not_called()
        self.assertEqual(files(), initial)

    def test_unknown_or_incomplete_build_is_quarantined(self):
        before = self.check()
        self.install("101")
        after = self.check(previous=before)
        self.assertFalse(after["local_ok"])
        self.assertTrue(after["klink"]["ok"])
        self.assertIn("steam.build", after["changes"])
        self.assertEqual(after["steam"]["build"], "101")
        self.assertTrue(before["local_ok"])
        self.install("100", target="101")
        self.assertIsNone(self.check()["steam"]["build"])

    def test_nonlocal_inputs_and_damaged_history_do_not_trigger_network(self):
        with patch.object(sources.urllib.request, "build_opener") as network:
            with patch.object(sources, "_kernel") as read_kernel:
                for where in ("", r"\\host\share", "https://outside.invalid/home"):
                    report = sources.check_sources(self.manifest, where)
                    self.assertFalse(report["local_ok"])
                    self.assertTrue(report["steam"]["ok"])
                read_kernel.assert_not_called()
            report = self.check(previous={"fingerprints": None})
            self.assertTrue(report["local_ok"])
            self.assertEqual(report["changes"], [])
            self.assertIn("损坏", report["errors"][0])
            network.assert_not_called()

    def test_changed_samples_and_manifest(self):
        before = self.check()
        mtime = self.pak.stat().st_mtime_ns
        with self.pak.open("r+b") as output:
            output.seek(130000)
            output.write(b"1")
        os.utime(self.pak, ns=(mtime, mtime))
        after = self.check(previous=before)
        self.assertEqual(after["changes"], ["steam.pak"])
        self.listing.write_bytes(self.listing.read_bytes() + b"\n")
        self.assertFalse(self.check()["steam"]["ok"])

    def test_changed_data_and_rewritten_lock_cannot_certify_themselves(self):
        before = self.check()
        name = "card-ir.json"
        put(self.data / name, b"changed")
        after = self.check(previous=before)
        self.assertEqual(after["klink"]["mismatches"], [name])
        self.assertFalse(after["local_ok"])
        self.assertEqual(after["changes"], ["klink.data." + name])
        self.lock["data"][name] = sha256(b"changed").hexdigest()
        put(self.lock_path, json.dumps(self.lock).encode())
        self.assertEqual(self.check()["klink"]["unreviewed"], ["klink.lock"])
        self.lock["data"]["../outside"] = "bad"
        put(self.lock_path, json.dumps(self.lock).encode())
        self.assertIn("文件名", self.check()["klink"]["error"])
        put(self.lock_path, b"{")
        self.assertFalse(self.check()["klink"]["ok"])

    def test_local_sources_and_extensions_exclude_build_noise(self):
        base = self.check()
        put(self.home / "KLink.Bot/obj/test.cs", b"generated")
        self.assertEqual(self.check(previous=base)["changes"], [])
        self.trial.write_bytes(b"// edit")
        self.probe.write_bytes(b"// updated driver")
        self.assertEqual(self.check(previous=base)["changes"], ["klink.bridge", "klink.extensions"])
        self.cs.write_bytes(b"// new code")
        self.dll.write_bytes(b"new stub")
        candidate = self.check(previous=base)
        self.assertFalse(candidate["local_ok"])
        self.assertEqual(set(candidate["klink"]["unreviewed"]), {"klink.core", "klink.dll"})

    def test_public_metadata_only_and_no_false_changes_when_offline(self):
        before = self.check()
        calls = []
        def read(request, timeout):
            calls.append(request.full_url)
            self.assertEqual(request.get_method(), "GET")
            self.assertIsNone(request.data)
            self.assertEqual(request.get_header("Accept"), "application/vnd.github.sha")
            self.assertFalse(request.has_header("Authorization"))
            self.assertEqual(timeout, 4)
            return BytesIO(b"c" * 40)
        with patch.object(sources.urllib.request, "build_opener") as opener:
            opener.return_value.open.side_effect = read
            changed = self.check(previous=before, online=True, timeout=4)
        self.assertEqual(set(calls), {f"https://api.github.com/repos/Xuewu-awa/{repo}/commits/HEAD"
                                     for repo in sources.PINS})
        self.assertEqual(len(calls), 2)
        self.assertEqual(set(changed["changes"]), {"upstream.KLink-dotnet", "upstream.KLink-bot"})
        later = self.check(previous=changed)
        self.assertEqual(later["changes"], [])
        with patch.object(sources, "_head", return_value="c" * 40):
            self.assertEqual(self.check(previous=later, online=True)["changes"], [])

    def test_online_corrupt_or_disconnected_never_disables_local_run(self):
        with patch.object(sources.urllib.request, "build_opener") as opener:
            opener.return_value.open.side_effect = [BytesIO(b"not a SHA"), IncompleteRead(b"bad")]
            result = self.check(online=True)
            self.assertTrue(result["local_ok"])
            self.assertEqual(len(result["errors"]), 2)
            self.assertTrue(all(x["status"] == "error" for x in result["upstream"].values()))
            opener.return_value.open.side_effect = TimeoutError()
            self.assertTrue(self.check(online=True)["local_ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
