"""Same-build inspection and a new manifest identity, no installation changes."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import inventory, revision, helper_evidence, static_evidence
from kards_rules.pipeline import helper_status
from kards_rules.analysis import inspect_card
from kards_rules.alignment import HOME, load_index


class VersionEvidence(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(id=k, sha256=v, status="matched", size=30, kind="order", parent_verified=True,
                          official_id=k, official_status="matched", steam_build="200")
                     for k, v in (("first", "a"), ("second", "new"), ("other", "c"))]
        self.inv = dict(source=dict(steam_build="200"), cards=self.rows, catalog=dict(available=True,
                        total=3, matched=3))
        self.helpers = dict(status="inferred", source=dict(steam_build="200", exact_plaintext=True,
                            rescanned=True, sha256=helper_evidence.DIGEST))
        patched = patch.object(revision, "_reviewed", return_value={"first":(30, "a"), "second":(30, "b")})
        patched.start()
        self.addCleanup(patched.stop)

    def test_change_is_a_candidate_only_with_a_same_kind_anchor(self):
        status = revision.qualify(self.inv, self.helpers)
        self.assertEqual([status[k] for k in ("exact","changed","isolated")], [1,1,1])
        profile = dict(reference_pinned=True, keyword_match=True, differing_fields=["defense"])
        self.assertTrue(revision.can_evaluate(self.rows[1], profile, self.helpers))
        self.assertFalse(revision.can_evaluate(self.rows[1], dict(profile, differing_fields=["keywords"]), self.helpers))
        self.assertFalse(revision.can_evaluate(self.rows[2], profile, self.helpers))
        self.rows[0]["kind"] = "infantry"
        self.assertEqual(revision.qualify(self.inv, self.helpers)["changed"], 0)
        self.assertFalse(revision.proof(self.rows[1]))

    def test_changed_helper_or_stale_identity_withdraws_the_right_to_reuse(self):
        first, second, _ = self.rows
        revision.qualify(self.inv, self.helpers)
        self.assertTrue(revision.proof(first))
        self.assertFalse(revision.proof(dict(first, steam_build="202")))
        self.assertFalse(revision.proof(dict(first, sha256="stale")))
        self.assertFalse(revision.proof(dict(second, id="first")))
        revision.qualify(self.inv, {})
        self.assertFalse(revision.can_evaluate(first, {}, self.helpers))
        self.assertFalse(revision.proof(second))

    def test_ambiguous_membership_cannot_authorize_a_changed_record(self):
        self.inv["catalog"]["matched"] -= 1
        self.assertEqual(revision.qualify(self.inv, self.helpers)["changed"], 0)
        self.rows[0]["status"] = "conflict"
        self.assertEqual(revision.qualify(self.inv, self.helpers)["isolated"], 3)

    def test_new_build_static_actions_require_unchanged_named_record(self):
        revision.qualify(self.inv, self.helpers)
        for row in self.rows:
            row["static"] = dict(id=row["id"], sha256=row["sha256"], steam_build="200", eligible_for_probe=True)
        units = revision.unit_profiles(self.rows)
        self.assertEqual(set(units), {"first"})
        self.assertTrue(revision.same_static(units["first"]))
        self.assertFalse(revision.same_static(dict(units["first"], steam_build="201")))
        self.assertFalse(revision.same_static(dict(units["first"], sha256="fake")))
        self.assertFalse(revision.same_static(self.rows[0]["static"]))
        self.assertNotIn("identity", self.rows[0]["static"])
        self.rows[0]["status"] = "conflict"
        self.assertFalse(revision.unit_profiles(self.rows))


@unittest.skipUnless(inventory.STEAM.exists() and HOME.exists(), "local sources required")
class UnchangedRecords(unittest.TestCase):
    def test_new_version_rediscovers_the_actual_body_and_rereads_an_unchanged_record(self):
        inv = inventory.scan()
        sample = next(x for x in inv["cards"] if x["id"] == "card_event_minority_recruits")
        original = deepcopy(sample)
        original.update(parent_verified=True, steam_build="99000001")
        simulated = dict(cards=[original], source=dict(steam_build="99000001"), catalog=dict(available=False))
        with patch.object(inventory, "_build", return_value="99000001"):
            current = helper_status(inventory.STEAM)
            self.assertTrue(current["source"]["rescanned"])
            self.assertEqual(current["source"]["steam_build"], "99000001")
            self.assertEqual(revision.qualify(simulated, current)["exact"], 1)
            row = inspect_card(original, inventory.STEAM, load_index(HOME)[0], helpers=current,
                               static_reference=static_evidence.load_reference(HOME))
            self.assertTrue(row["compiled"], row["reason"])
            self.assertEqual(row["static"]["steam_build"], "99000001")
            self.assertEqual(row["grade"], "red")
            self.assertFalse(row["executable"])
