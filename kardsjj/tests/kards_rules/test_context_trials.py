from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import context_trials as contexts


EVENT = "OnEnterPlay"
KEY = "contexts/OnEnterPlay/0"


def subject():
    return dict(id="c", official_id="official", compiled=True, program_sha256="p", kind="tank", entries={EVENT: 0},
                executable=False, grade="red", static={"differing_fields": []})


def scene():
    t = dict(name="c", seed=2, context="reference", status="vm_warning", event=EVENT, accepted=True,
             grade="yellow", paired=True, repeatable=True, extraChange=True, eligible=False, entryReached=True,
             experiment=dict(matched=True), missing=["ChangeAttack"], control=dict(status="entry_not_reached",
                entryReached=False, extraChange=False, sceneAfter={"hq": [20, 20]}),
             settlement=dict(settled_fields=["units"]))
    group = dict(name="c", event=EVENT, seed=2, eligible=False, ok=False, repeatable=True, sha256="a",
                 replay_sha256="a", samples=[t], reference={"accepted": True}, accepted_count=1)
    return {KEY: dict(event=EVENT, groups={"c": group}, seed=2, failures={}, driver="driver")}


class SupplementalTests(unittest.TestCase):
    def test_plan_is_independent_of_prior_result_and_preserves_zero_pc(self):
        c = subject()
        self.assertIn(KEY, contexts.plan([c], {}, {}, set()))
        c["executable"] = True
        self.assertIn(KEY, contexts.plan([c], {}, {}, set()))
        self.assertEqual({}, contexts.plan([c], {"c": {"ok": True}}, {}, set()))
        self.assertEqual({}, contexts.plan([c], {}, {EVENT: {"c": {"ok": True}}}, set()))
        self.assertEqual({}, contexts.plan([dict(c, kind="countermeasure")], {}, {}, set()))

    def test_declaration_drift_keeps_evidence_but_blocks_credit(self):
        c = subject()
        c["static"]["differing_fields"] = ["trigger_count"]
        result = contexts.attach([c], scene())
        self.assertEqual(result["verified"], 0)
        self.assertEqual(c["grade"], "red")
        self.assertFalse(c["contexts"][EVENT]["reference"]["accepted"])
        self.assertTrue(c["contexts"][EVENT]["samples"][0]["paired"])

    def test_missing_comparison_never_earns_credit(self):
        for key, bad in (("paired", False), ("repeatable", False), ("experiment", {}),
                         ("event", "OnEndOfTurn"), ("control", None), ("settlement", {})):
            batch = scene()
            batch[KEY]["groups"]["c"]["samples"][0][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                contexts.attach([subject()], batch)

    def test_verified_event_cannot_discard_the_original_diagnostic(self):
        original = scene()
        c = subject()
        result = contexts.attach([c], original)
        self.assertEqual(result["added"], ["c"])
        self.assertEqual(c["grade"], "yellow")
        self.assertEqual(c["contexts"][EVENT]["samples"][0]["status"], "vm_warning")
        self.assertEqual(c["contexts"][EVENT]["samples"][0]["missing"], ["ChangeAttack"])
        self.assertEqual(original, scene())
