"""Real paid plays with conditional damage, changes, and destruction."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from kards_rules import alignment, targeted_contexts as targeted, inventory
from kards_rules.targeted_contexts import receipts, evidence, fixtures as fx
from kards_rules.storage import digest


REPORT=ROOT/"data/kards-rules/27198077/27198077-3dfe4458af1511dbc113/report.json"
LOCAL=bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
           and (alignment.HOME/"KLink.Bot").is_dir())



class TargetChecks(unittest.TestCase):
    def test_candidate_requires_current_play_entry(self):
        card=dict(official_id=1,entries={fx.PLAY:20},dependencies=[fx.GET],compiled=True,grade="red")
        entries=[card,dict(card,entries={}),dict(card,dependencies=[]),dict(card,compiled=False),
                 dict(card,executable=True),dict(card,grade="yellow"),dict(card,official_id=None)]
        self.assertEqual(["0"],fx.candidates({str(i):r for i,r in enumerate(entries)}))

    def test_mobilize_is_friendly_and_precedes_query(self):
        def card(uid,who,defense,label):
            return dict(id=uid,owner=who,name="unit",zone=who+4,defense=defense,max_defense=5,
                        words=["Mobilize"] if label else [])
        witness=card(9,2,5,True)
        obj=card(22,2,3,False)
        state=dict(active=1,battle=[9,22],units=[obj,witness])
        data=dict(definitions=dict(unit=dict(stats=dict(kind="infantry"))))
        pred=dict(family="mobilize",cap=3)
        self.assertEqual((False,"has_friendly_mobilize","",None),receipts.eligibility(state,data,pred,22))
        witness.update(owner=1,zone=5)
        self.assertEqual((True,"","",22),receipts.eligibility(state,data,pred,22))
        obj.update(defense=4)
        self.assertEqual((False,"unit_with_x_or_less_defense","3",22),receipts.eligibility(state,data,pred,22))

    def test_zero_damage_claim_requires_all_replays(self):
        row=dict(scene=dict(receiver=22),missing=[dict(fn=fx.HIT,param=6)],applied=[],
                 receipts=[dict(fn=fx.HIT,inputs=[22,0,31,False,False,False,None])],
                 before=dict(units=[dict(id=22,zone=5,defense=2)]),
                 after=dict(units=[dict(id=22,zone=5,defense=2)]),
                 diagnostics=["[!] DamageCard 返回 null，输出槽未写入"],evidence=[])
        with self.assertRaisesRegex(ValueError,"zero_return_changed"):
            receipts.repair(row,[],{},dict(damage=dict(routine=51,result_pc=386,output_slot=6)))

    def test_readback_must_match_paid_operation(self):
        action=dict(fn="GetOperationKreditsSpentThisTurn",subject=31,inputs=[None],result=2)
        state=dict(active=2,spent=2)
        receipts._read(action,state,{})
        with self.assertRaisesRegex(ValueError,"different_read"):
            receipts._read(dict(action,result=1),state,{})
        with self.assertRaisesRegex(ValueError,"unbound_read"):
            receipts._read(dict(action,fn="unknown"),state,{})


@unittest.skipUnless(LOCAL,"requires the archived local snapshot and independent kernel")
class CurrentBuild(unittest.TestCase):
    def test_target_gate_and_settlement_for_both_owners(self):
        prior=json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM)!=prior["build"]:
            raise unittest.SkipTest("client has changed")
        rows={r["id"]:r for r in prior["cards"]}
        original=digest(prior["cards"])
        batch=targeted.observe(prior["cards"],prior["catalog"],prior["helpers"],seed=27198077)
        self.assertEqual(original,digest(prior["cards"]))
        self.assertEqual(targeted.context_info()["driver_sha256"],batch["driver_sha256"])
        self.assertEqual(targeted.summary(batch),batch["summary"])
        for k,v in dict(tested=23,effect_cards=8,cases=100,accepted=44,mirrors=22,negative=56,denied=40,
                        other_target_available=18,short=16,triggered_history=10,destroyed=12,trials=36,
                        issues={},incomplete={}).items():
            self.assertEqual(v,batch["summary"][k],k)
        groups=json.loads(json.dumps(batch["groups"]))
        self.assertEqual("ea9fb23f0056b3bdafe4d9a4c4f57cce7c29dec115c012487678cc43781fdfdb",digest(groups))
        for name,g in groups.items():
            check=deepcopy(g)
            evidence.pair(check)
            self.assertEqual(digest(g),digest(check))
            for item in g["samples"]:
                self.assertFalse(item["effect_verified"] or item["output_verified"] or item["eligible"])
                if item["accepted"]:
                    evidence.validate(item,rows[name])
        by_family={g["predicate"]["family"]:g for g in groups.values() if g["accepted"]}
        def sample(family,pack):
            return next(r for r in by_family[family]["samples"] if r["scene"]["pack"]==pack)
        self.assertEqual([50],sample("prior_infantry","other_unit")["settlement"]["contributors"])
        self.assertEqual(22,sample("prior_infantry","other_unit")["target"]["receiver"])
        self.assertEqual([1,2],[sample("operation",p)["settlement"]["value"] for p in ("one","normal")])
        self.assertEqual([3,6,0,0],[sample("front_cost",p)["settlement"]["value"] for p in
                                 ("normal","double","foreign","support")])
        self.assertTrue(sample("unit_margin","lethal")["settlement"]["destroyed"])
        self.assertFalse(sample("unit_margin","zero")["settlement"]["applied"])
        self.assertEqual(["DamageCard"],[m["fn"] for m in
                         sample("unit_margin","zero")["experiment"]["active"]["missing"]])
        self.assertFalse(sample("mobilize","above")["target"]["acted"])
        self.assertTrue(sample("mobilize","above")["target"]["available"])
        self.assertIsNone(sample("mobilize","missing")["target"]["output"]["targetedCard"])
        for change in (lambda r:r["target"]["output"].update(targetedCard=1),
                       lambda r:r["settlement"]["applied"][0].update(value=4),
                       lambda r:r["settlement"]["writes"][0][1].__setitem__(0,1),
                       lambda r:r["settlement"].update(cost=0),lambda r:r["target"].update(allowed=False),
                       lambda r:r["settlement"].update(spent=0),lambda r:r["experiment"].update(repeats=[]),
                       lambda r:r["experiment"].update(trials=[]),lambda r:r["difference"].update(in_window={})):
            changed=deepcopy(by_family["operation"])
            record=next(t for t in changed["samples"] if t["accepted"])
            change(record)
            record["record_sha256"]=evidence._stamp(record)
            evidence.pair(changed)
            self.assertFalse(changed["accepted"])
        missing=deepcopy(by_family["prior_infantry"])
        missing["samples"].pop()
        evidence.pair(missing)
        self.assertFalse(missing["accepted"])


if __name__=="__main__":
    unittest.main()
