import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import hand_replies as replies, revision, passive_events
from kards_rules.predicate_trials import names
from kards_rules.analysis import field_only


def masked(opaque):
    slots = [119, 120] if opaque else []
    marker = dict(corresponds=True, slots=slots, otherKeys=0, digest="a" * 64)
    return dict(before=dict(flags={"31": "x"} if opaque else {}),
                after=dict(flags={"31": "y" if opaque else "z", "99": "p"}),
                initialNames=marker, finalNames=dict(marker, otherKeys=1, digest="b" * 64))


class MaskedNames(unittest.TestCase):
    def test_removes_only_two_local_name_parameters_and_preserves_source(self):
        plan = dict(opaque={"one": [119, 120]}, programs={"one": dict(definition={})},
                    definitions={"one": dict(customName1="opaque", customName2="opaque", cost=3)})
        out = names.removed(plan, ["one"])
        self.assertEqual(out["definitions"]["one"], dict(customName1="None", customName2="None", cost=3))
        self.assertEqual(plan["definitions"]["one"]["customName1"], "opaque")
        plan["opaque"]["one"].append(121)
        with self.assertRaises(ValueError):
            names.removed(plan, ["one"])

    def test_typed_digest_and_skipped_arm_cannot_be_erased(self):
        original = dict(masked(True), control=masked(True))
        erased = dict(masked(False), control=masked(False))
        names.pair(original, erased, [119, 120])
        self.assertTrue(original.pop("name_check")["matched"])
        for mutation in (lambda c: c["finalNames"].update(digest="c" * 64),
                         lambda c: c["after"]["flags"].update({"99": "x"}),
                         lambda c: c["initialNames"].update(corresponds=False),
                         lambda c: c["control"]["finalNames"].update(otherKeys=2),
                         lambda c: c["after"]["flags"].pop("31")):
            clean, changed = deepcopy(original), deepcopy(erased)
            mutation(changed)
            names.pair(clean, changed, [119, 120])
            self.assertFalse(clean["name_check"]["matched"])


class Answers(unittest.TestCase):
    def setUp(self):
        row = dict(id="test", official_id=11, grade="red", executable=False, assumptions=[], abi_changes=[],
                   static=dict(wait_for_hand_target=True), query_checks={passive_events.HAND: dict(query_verified=True)},
                   program_sha256="e" * 64, has_hand_entry=True, entries={"OnHandTargetSelected": 99})
        self.report = dict(cards=[row])
        ids = [51, 52]
        samples = [dict(label="pair", name="test", expected_ids=ids, answerIndex=i, hand_id=k,
                        lastHandTarget=k, selected=dict(id=k), selectionEvents=[dict(chosenId=k, entry=99,
                        entryReached=True)], accepted=True, grade="yellow", eligible=False, counterOnly=True,
                        seed=2, repeatable=True, digests=["a", "a", "b", "c", "b"], missing=[],
                        offers=[dict(id=j, name="twin") for j in ids], after={"flag": 1},
                        control=dict(skipped=1, answer=k, after={})) for i, k in enumerate(ids)]
        groups = dict(test=dict(name="test", accepted=True, accepted_count=2, samples=samples, eligible=False,
                                empty="zero_ignored", source=replies._snapshot(row)))
        self.batch = dict(build=revision.BASE, seed=2, groups=groups, summary=replies.verification.summary(groups),
                          modes=replies.MODES, eligible=False, live_verified=False)

    def test_requires_verified_query_and_hand_wait(self):
        h = dict(selection_output=True, counter_outputs=True)
        self.assertTrue(replies.plan(self.report["cards"], h, revision.BASE))
        for key, val in (("query_checks", {}), ("static", dict(wait_for_hand_target=False)),
                         ("grade", "yellow"), ("official_id", None)):
            row = dict(self.report["cards"][0], **{key: val})
            self.assertFalse(replies.plan([row], h, revision.BASE))

    def test_both_same_name_instances_have_a_real_effect(self):
        replies.attach(self.report, self.batch)
        row = self.report["cards"][0]
        self.assertTrue(row["executable"] and field_only(row))
        self.assertEqual(row["grade"], "yellow")
        self.assertEqual(self.batch["summary"]["twins"], 2)

    def test_wrong_instance_replay_callback_or_source_is_rejected(self):
        for mutation in (lambda s: s["selected"].update(id=52),
                         lambda s: s["digests"].__setitem__(4, "x"),
                         lambda s: s["selectionEvents"][0].update(entry=2),
                         lambda s: s["selectionEvents"].append(s["selectionEvents"][0]),
                         lambda s: s.update(answerIndex=-1),
                         lambda s: s["expected_ids"].__setitem__(0, 0),
                         lambda s: s["control"].update(skipped=0)):
            batch = deepcopy(self.batch)
            mutation(batch["groups"]["test"]["samples"][0])
            with self.assertRaises(ValueError):
                replies.attach(deepcopy(self.report), batch)
        self.report["cards"][0]["static"]["cost"] = 1
        with self.assertRaises(ValueError):
            replies.attach(self.report, self.batch)
