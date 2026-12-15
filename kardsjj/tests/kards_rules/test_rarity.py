from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import rarity


class IndependentRarity(unittest.TestCase):
    @unittest.skipUnless(os.getenv("KARDS_OFFICIAL_SNAPSHOT"), "requires original official response")
    def test_approved_public_fingerprint(self):
        proof = rarity.attest(os.environ["KARDS_OFFICIAL_SNAPSHOT"])
        self.assertEqual(proof["count"], 1745)
        self.assertEqual(proof["counts"], dict(Common=587, Uncommon=462, Rare=406, Unique=290))

    def test_new_build_must_agree_on_every_value(self):
        faces = {"a": dict(official_id="id1", import_id="x", rarity="Limited"),
                 "b": dict(official_id="id2", import_id="y", rarity="Elite")}
        model = dict(build="3", catalog_sha256="foo",
                     definitions={"a": {"rarity":"Uncommon"}, "b": {"rarity":"Unique"}},
                     unknown={"a":{"rarity":"no_comparison","keywords":"no_comparison"},
                              "b":{"rarity":"legacy_difference"}})
        for change in (None, "Unexpected", "Special"):
            current = deepcopy(model)
            wrong = deepcopy(faces)
            wrong["b"]["rarity"] = change
            rarity.bind(current, wrong)
            self.assertEqual(current["unknown"], model["unknown"])
            self.assertFalse(current["rarity_evidence"]["matched"])
        rarity.bind(model, faces)
        self.assertEqual(model["unknown"]["a"], {"keywords":"no_comparison"})
        self.assertEqual(model["unknown"]["b"], {"rarity":"legacy_difference"})
        self.assertEqual(model["rarity_evidence"]["recovered"], 1)
