"""Negative controls and pinned integration tests for the build-specific creation receipts."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from kards_rules import alignment,battlefield_spawns as engine,inventory
from kards_rules.battlefield_spawns import receipts,evidence,fixtures as fx,settlement
from kards_rules.storage import digest


REPORT=ROOT/"data/kards-rules/27198077/27198077-5eb74a2c6e1728b0cccf/report.json"
LOCAL=bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
           and (alignment.HOME/"KLink.Bot").is_dir())


class Selection(unittest.TestCase):
    def test_requires_entry_and_dependency(self):
        r=dict(official_id="ok",compiled=True,grade="red",entries={fx.START:10},dependencies=[fx.SPAWN])
        rows=[r,dict(r,entries={"OnOtherCardPlayedFromHand":1}),dict(r,dependencies=["SpawnCardInHandBySide"]),
              dict(r,official_id=None),dict(r,compiled=False),dict(r,grade="yellow"),dict(r,executable=True)]
        self.assertEqual(["0"],fx.candidates({str(i):v for i,v in enumerate(rows)}))
        self.assertFalse(fx.matches(dict(entries=None,dependencies=None)))

    def test_negatives_are_separate_from_turn_independent_spawns(self):
        self.assertTrue(settlement.expected_effect(dict(family="twins"),"own"))
        self.assertFalse(settlement.expected_effect(dict(family="opponent_turn"),"own"))
        self.assertFalse(settlement.expected_effect(dict(family="countdown"),"short"))
        self.assertFalse(settlement.expected_effect(dict(family="repaired"),"partial"))
        self.assertFalse(settlement.expected_effect(dict(family="converted"),"other"))
        self.assertFalse(settlement.expected_effect(dict(family="recalled"),"destroy"))

    def test_undocumented_or_lost_warning_is_rejected(self):
        row=dict(missing=[dict(fn=fx.CIPHER)],diagnostics=["[!] SetCardsSeenByCipher 返回 null，输出槽未写入"],outputs=[])
        with self.assertRaisesRegex(ValueError,"incomplete_return_trials"):
            receipts.repair(row,[],{}, {})
        with self.assertRaisesRegex(ValueError,"unknown_warning"):
            receipts.repair(dict(row,diagnostics=[]),[],{}, {})

    def test_slot_perturbation_must_preserve_every_other_field(self):
        row=dict(missing=[dict(source=31,pc=1,fn=fx.CIPHER,param=3,slot="pin")],
                 diagnostics=["[!] SetCardsSeenByCipher 返回 null，输出槽未写入"],outputs=[],
                 scene=dict(name="actor"),evidence=[],after={"counter":0})
        altered=dict(row,after={"counter":1},diagnostics=[],missing=[])
        with self.assertRaisesRegex(ValueError,"output_changes_execution"):
            receipts.repair(row,[altered]*3,{}, {})


@unittest.skipUnless(LOCAL,"requires archived build, local readable client and offline kernel")
class CurrentBuild(unittest.TestCase):
    def test_battlefield_creation_in_real_event_windows(self):
        source=json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM)!=source["build"]:
            raise unittest.SkipTest("local build changed")
        before=digest(source["cards"])
        rows={r["id"]:r for r in source["cards"]}
        out=engine.observe(source["cards"],source["catalog"],source["helpers"],seed=27198077)
        self.assertEqual(before,digest(source["cards"]))
        self.assertEqual(out["driver_sha256"],engine.context_info()["driver_sha256"])
        out=json.loads(json.dumps(out))
        self.assertEqual(out["summary"],engine.summary(out))
        for k,v in dict(tested=14,cases=58,effect_cards=10,accepted=32,mirrors=16,negative=24,denied=16,
                        created=44,delayed=8,restored_pins=20,altered_grants=4,methods={"3":8,"6":36},
                        issues={"unresolved_dispatch:SpawnCardOnBattlefield<unrevealed-covert>":2}).items():
            self.assertEqual(v,out["summary"][k],k)
        groups=out["groups"]
        self.assertEqual("c8041b605e5ed114543945ea13725dfd3f8e519d556879528fa14da5b16fdfbf",digest(groups))
        for n,g in groups.items():
            copy=deepcopy(g)
            evidence.pair(copy)
            self.assertEqual(digest(g),digest(copy))
            self.assertFalse(g["effect_verified"] or g["output_verified"] or g["eligible"])
            for sample in g["samples"]:
                if sample["accepted"]:
                    evidence.validate(sample,rows[n])

        def first(family,pack="normal"):
            return next(s for g in groups.values() if (g.get("predicate") or {}).get("family")==family
                        for s in g["samples"] if s["scene"]["pack"]==pack)
        for family in ("stored_id","stored_name","countdown"):
            enemy=first(family,"enemy")
            self.assertTrue(enemy["accepted"])
            child=enemy["settlement"]["spawned"][0]
            self.assertEqual("owner" if family=="countdown" else "opponent",child["side"])
            self.assertTrue(first(family,"invalid")["negative_verified"])
            self.assertFalse(first(family,"short")["target"]["allowed"])
        self.assertEqual([45,46],first("stored_name")["settlement"]["drawn"])
        self.assertEqual([22],first("cipher","intel")["settlement"]["revealed"])
        self.assertFalse(first("covert")["accepted"])
        self.assertEqual("disagrees_unread_dual",first("countdown")["experiment"]["active"]["returns"][0]["basis"])
        grant=next(g for g in groups.values() if (g.get("predicate") or {}).get("grants"))
        sample=grant["samples"][0]
        active=sample["experiment"]["active"]
        self.assertEqual([None,None],active["original"]["grant_targets"])
        self.assertEqual([7001,7002],[o["value"] for o in active["outputs"]])
        for test in ("mismatched_pin","occupied","missing_pair","same_id","changed_original"):
            forged=deepcopy(grant)
            s=forged["samples"][0]
            if test=="mismatched_pin":
                s["experiment"]["active"]["outputs"][1]["param"]=11
            if test=="occupied":
                s["settlement"]["spawned"][0]["slot"]=5
            if test=="same_id":
                s["settlement"]["spawned"][1]["id"]=7001
            if test=="missing_pair":
                forged["samples"].pop()
            if test=="changed_original":
                s["experiment"]["active"]["original"]["grant_targets"][0]=7001
            else:
                s["record_sha256"]=evidence._stamp(s)
            evidence.pair(forged)
            self.assertFalse(forged["accepted"],test)
