"""A simulated future update kept entirely in memory. No writing to Steam."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import (library_delta as ld, inventory, updates, alignment, revision, helper_evidence as he,
                         static_evidence, analysis, pipeline)
from kards_rules.bytecode import Reader, decode
from kards_rules.storage import fingerprint

BUILD = "99127198"


def flip(body, idx, pc):
    result = bytearray(body)
    fn = decode(body)[idx]
    reader = Reader(body[fn.offset + 8:fn.offset + 8 + fn.size])
    while reader.pc < pc:
        reader.expr()
    assert reader.pc == pc
    expr = reader.expr()
    offset = fn.offset + 8 + reader.at - 1
    assert expr[0] == "set" and type(expr[2][1]) is bool and result[offset] in (0x27, 0x28)
    result[offset] = 0x4f - result[offset]
    return bytes(result)


@unittest.skipUnless(inventory.STEAM.exists() and alignment.HOME.exists(), "local sources needed")
class ChangedLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body, _ = he.reviewed_export(inventory.STEAM)
        cls.altered = flip(cls.body, 102, 634)
        cls.delta = ld.compare(cls.altered, BUILD)
        cls.index, cls.reference_sha = alignment.load_index()
        cls.review = ld._baseline()
        cls.cards = {c["id"]: c for c in inventory.scan()["cards"] if c["status"] == "matched"}

    def test_exact_identity_or_unknown_envelope_never_gets_limited_approval(self):
        with self.assertRaises(ValueError):
            ld.compare(self.body, BUILD)
        with self.assertRaises(ValueError):
            ld.compare(self.altered, he.BUILD)
        with self.assertRaises(ValueError):
            ld.compare(self.altered + b"\x00", BUILD)
        with self.assertRaises(ValueError):
            ld.compare(self.altered[:50000], BUILD)

    def test_direct_change_and_unchanged_declared_outputs(self):
        m = self.delta["mechanisms"]
        self.assertEqual(m["changed"], ["routine/102"])
        self.assertEqual(m["withdrawn"], ["ForceCardChangeLocation"])
        self.assertIn("DrawCardsFromDeckBySide", self.delta["result_slots"])
        self.assertNotIn("ForceCardChangeLocation", self.delta["result_slots"])
        self.assertNotIn("source", self.delta)
        self.assertFalse(self.delta["eligible"])
        self.assertTrue(ld.permitted(self.delta, BUILD, self.reference_sha))
        self.assertFalse(ld.permitted(dict(self.delta, result_slots={}), BUILD, self.reference_sha))
        self.assertFalse(ld.permitted(self.delta, BUILD, "wrong"))
        self.assertFalse(ld.permitted(self.delta, he.BUILD, self.reference_sha))

    def test_transitive_impact_and_removed_edge(self):
        m = ld.compare(flip(self.body, 42, 5), BUILD)["mechanisms"]
        self.assertEqual(set(m["withdrawn"]), {"ChangeUnitOwnership", "TakeControlOfEnemyUnit", "ReleaseControlOfEnemyUnit"})
        self.assertNotIn("TakeControlOfEnemyUnit", m["bindings"])
        self.assertIn("ChangeAttack", m["bindings"])
        old = dict(self.review, review=dict(graph=self.review["review"]))
        self.assertEqual(updates.changed_functions(dict(mechanisms=old), m), m["affected"])
        changed = dict(m, graph=dict(m["graph"]))
        changed["graph"].pop("TakeControlOfEnemyUnit")
        self.assertIn("TakeControlOfEnemyUnit", updates.changed_functions(dict(mechanisms=old), changed))
        self.assertFalse(set(m["review"]["graph"]) & set(m["bindings"]))

    def test_pipeline_uses_current_body_and_cannot_admit_an_affected_card(self):
        candidate = flip(self.body, 32, 456)
        changed = ld.compare(candidate, BUILD)
        records = [dict(self.cards[k], parent_verified=True, steam_build=BUILD) for k in
                   ("card_event_lend_lease", "card_event_resolute_defense")]
        inv = dict(cards=records, source=dict(steam_build=BUILD), catalog=dict(available=False))
        with patch.object(inventory, "_build", return_value=BUILD), \
                patch.object(pipeline, "inspect_helpers", side_effect=ValueError("not exact")), \
                patch.object(ld, "inspect", return_value=changed):
            current = pipeline.helper_status(inventory.STEAM)
            self.assertEqual(updates.mechanism_index(None, current), changed["mechanisms"])
            self.assertEqual(revision.qualify(inv, current)["status"], "static_only")
            self.assertFalse(revision.can_evaluate(records[0], {}, current))
            stamp = revision.qualify(inv, current, reference_sha256=self.reference_sha)
            self.assertEqual((stamp["status"], stamp["exact"]), ("limited", 2))
            ref = static_evidence.load_reference(alignment.HOME)
            first, second = [analysis.inspect_card(c, inventory.STEAM, self.index, helpers=current, static_reference=ref)
                             for c in records]
            self.assertTrue(first["compiled"], first["reason"])
            self.assertFalse(first["executable"])
            self.assertFalse(second["compiled"])
            self.assertIn("ChangeAttack", second["reason"])
            trial = analysis.probe_group({first["id"]: first["program_sha256"]}, {first["id"]: records[0]},
                                         inventory.STEAM, self.index, alignment.HOME, pipeline.SEED, helpers=current)
            analysis.attach_trials([first], trial)
            self.assertTrue(trial[first["id"]]["repeatable"])
            self.assertTrue(first["executable"])
            self.assertEqual(first["grade"], "yellow")
            self.assertIsNone(pipeline._control_release(None, {}))

    def test_ambiguous_record_or_bad_hash_is_unusable(self):
        candidate = dict(sha256=fingerprint(self.altered), size=len(self.altered), profile=dict(routines=300, decoded=300))
        found = dict(status="diagnostic_only", source=dict(steam_build=BUILD), matches=[], candidates=[candidate])
        with patch.object(ld.relocation, "locate_helper", return_value=found), \
                patch.object(ld.relocation, "read_body", return_value=self.altered):
            self.assertEqual(ld.inspect(None), self.delta)
            found["candidates"].append(candidate)
            with self.assertRaisesRegex(ValueError, "唯一"):
                ld.inspect(None)
            candidate["sha256"] = "changed"
            with self.assertRaisesRegex(ValueError, "指纹"):
                ld.inspect(None)
