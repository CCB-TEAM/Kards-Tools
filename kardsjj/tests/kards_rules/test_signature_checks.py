"""A recovered entry can never promote an entire card through the batch adapter."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from kards_rules import alignment, inventory
from kards_rules.storage import digest


REPORT = ROOT / "data/kards-rules/27198077/27198077-54073f4a7c909a508fe2/report.json"
LOCAL = bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
             and (alignment.HOME / "KLink.Bot").is_dir())
from kards_rules import signature_checks as checks, signature_bodies as bodies


class DependencyGate(unittest.TestCase):
    def test_missing_upstream_job(self):
        for obj in ({}, {"signature_checks": {}}, {"native_signature_checks": {}}):
            self.assertEqual(checks.entry_jobs(obj, {}, {}), {})

    def test_mismatched_proof_stops_before_execution(self):
        bad = dict(cards=[], signature_checks=dict(proof_sha256="bad"))
        with self.assertRaisesRegex(ValueError, "changed_signature_groups"):
            list(checks.sources(bad))


@unittest.skipUnless(LOCAL, "requires client, independent kernel and local archive")
class DirectEntries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        report = json.loads(REPORT.read_bytes())
        if report["build"] != inventory._build(inventory.STEAM):
            raise unittest.SkipTest("client changed")
        cls.catalog = report["catalog"]
        cls.report = report
        cls.seed = 27198077
        cls.request = checks.entry_jobs(report, {"veteran-actions": {}}, cls.catalog)[checks.BODIES]
        cls.proof = bodies.observe(report["cards"], cls.catalog, cls.request["shared"], cls.request["native"],
                                   report["helpers"], seed=cls.seed)

    def attach(self, candidate):
        checks.attach_entries(self.report, candidate, self.catalog, alignment.HOME, self.seed)

    def test_direct_observations_preserve_status(self):
        def state():
            return [(c["id"], c.get("grade"), c.get("executable"), c.get("generated")) for c in self.report["cards"]]
        before = state()
        self.assertEqual(self.proof["inputs"], self.request["body_inputs"])
        self.attach(self.proof)
        self.assertEqual(before, state())
        result = self.report["signature_body_checks"]
        self.assertFalse(result["eligible"] or result["normal_play_verified"])
        self.assertEqual(result["summary"]["entries"], 11)
        self.assertEqual(result["summary"]["direct_cases"], 28)
        self.assertEqual(result["summary"]["outcomes"]["rows_exchanged_position_differs"], 2)
        self.assertEqual(len([c for c in self.report["cards"]
                              if c.get("signature_bodies", {}).get("entries")]), 10)

    def test_corrupt_or_enabled_projection_is_rejected_even_after_resigning(self):
        for issue in ("step", "hp", "status", "seed", "promote"):
            sample = deepcopy(self.proof)
            entry = next(e for c in sample["cards"].values() for e in c["entries"].values()
                         if e["trial"].get("family") == "choice_damage")
            row = entry["trial"]["cases"][0]
            if issue == "step":
                row["paths"][-1] = -900
            elif issue == "hp":
                row["after"][0]["hp"] += 1
            elif issue == "seed":
                row["case"]["seed"] += 1
            elif issue == "promote":
                entry["eligible"] = True
            else:
                sample["default_enabled"] = True
            del sample["proof_sha256"]
            sample["proof_sha256"] = digest(sample)
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                self.attach(sample)
