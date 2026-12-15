"""Play the isolated kernel twice and reject plausible but mismatched deferred choices."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from kards_rules import alignment, hand_targets as hand, inventory
from kards_rules.hand_targets import choices, evidence, fixtures as fx
from kards_rules.storage import digest


REPORT=ROOT/"data/kards-rules/27198077/27198077-74fe79d620821c5f2c46/report.json"
LOCAL=bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
           and (alignment.HOME/"KLink.Bot").is_dir())


class QuerySeparation(unittest.TestCase):
    def test_requires_a_dispatcher_and_a_real_answer_entry(self):
        card=dict(official_id=1,compiled=True,executable=False,entries={fx.PLAY:10,fx.ANSWER:40},dependencies=[fx.OFFER])
        variants=[card,dict(card,entries={fx.ANSWER:40}),dict(card,entries={fx.PLAY:10}),
                  dict(card,dependencies=["GetChooseSpawnCards"]),dict(card,official_id=None),
                  dict(card,executable=True),dict(card,dependencies=[fx.HAND])]
        self.assertEqual(["0","6"],fx.candidates({str(i):r for i,r in enumerate(variants)}))

    def test_two_requests_require_cartesian_product_and_unanswered_controls(self):
        packs=fx.packs(dict(family="both_decks",stages=2,self_gate=True))
        self.assertEqual({(i,j) for i in range(3) for j in range(3)},
                         {tuple(ids) for tag,ids in packs.items() if tag.startswith("pick_")})
        self.assertEqual([0,-1],packs["decline_second"])
        self.assertEqual([-1],packs["decline"])

    def test_empty_reply_is_distinct_from_a_decline_and_from_a_chosen_card(self):
        scene=dict(name="probe",pack="empty",picks=[0])
        state=dict(active=1,cursor=0,units=[])
        lifecycle=dict(source=31,position=4,deferred=True,pending=0,awaiting=True,stop_further_actions=False)
        option=dict(source=31,kind="hand",id=0,empty=True)
        reply=dict(lifecycle,kind="hand",id=0,empty=True,pick=0,actual=True,items=[],before=state)
        row=dict(scene=scene,offers=[],filters=[],output_frames=[],trace=[dict(pc=15)],
                 replies=[reply],options=[option],windows=[dict(end=8)],
                 responses=[dict(lifecycle,phase="begin",hand_target=None),
                            dict(lifecycle,phase="end",hand_target=0,deferred=False,awaiting=False,position=8)])
        pred=dict(selector=fx.HAND,family="cheap_copy",pc=15,wait=True)
        call=dict(fn=fx.HAND,source=31,subject=31,start=1,end=2,inputs=[31,None],result=None,cursor=0,consumed=0)
        result=choices.request(row,state,{},pred,0,call)
        self.assertEqual(0,result["selected"])
        self.assertFalse(result["declined"])
        for faulty in (dict(reply,id=31),dict(reply,id=None),dict(reply,actual=False),dict(reply,awaiting=False)):
            with self.assertRaisesRegex(ValueError,"wrong_reply_source_or_state"):
                choices.request(dict(row,replies=[faulty]),state,{},pred,0,call)
        with self.assertRaisesRegex(ValueError,"wrong_hand_request"):
            choices.request(row,state,{},pred,0,dict(call,result=31))


@unittest.skipUnless(LOCAL,"requires an archived local snapshot and the independent kernel")
class CurrentBuild(unittest.TestCase):
    def test_real_selections_controls_and_rejection_of_tampering(self):
        prior=json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM)!=prior["build"]:
            raise unittest.SkipTest("client has changed")
        rows={r["id"]:r for r in prior["cards"]}
        original=digest(prior["cards"])
        result=hand.observe(prior["cards"],prior["catalog"],prior["helpers"],seed=27198077)
        self.assertEqual(original,digest(prior["cards"]))
        self.assertEqual(hand.context_info()["driver_sha256"],result["driver_sha256"])
        self.assertEqual(hand.summary(result),result["summary"])
        for k,v in dict(tested=17,effect_cards=7,cases=118,accepted=74,mirrors=37,negative=42,answered=94,
                        second=20,declined=16,suppressed=14,trials=52,native_difference=6,issues={},incomplete={},
                        isolated={"zero_id_fell_back_to_source":2}).items():
            self.assertEqual(v,result["summary"][k],k)
        groups=result["groups"]
        self.assertEqual("b0175d584e0b1ad346ce4c9b515cbb086d34cb769da2750d14061c6ca0684956",digest(groups))
        for name,g in groups.items():
            check=deepcopy(g)
            evidence.pair(check)
            self.assertEqual(digest(g),digest(check))
            for s in check["samples"]:
                self.assertFalse(s["effect_verified"] or s["output_verified"] or s["eligible"])
                if s["accepted"]:
                    evidence.validate(s,rows[name])
                if s["isolated"]:
                    self.assertFalse(s["accepted"])
                    self.assertEqual((0,31),(s["exclusion"]["argument"],s["exclusion"]["subject"]))
        group=groups["card_event_the_rock_of_gibraltar"]
        for edit in (lambda r:r["settlement"]["replies"][0].update(selected=31),
                     lambda r:r["settlement"]["replies"][1].update(event_target=7001),
                     lambda r:r["settlement"]["replies"][0].update(shuffled=[]),
                     lambda r:r["settlement"].update(withheld_generated=[]),
                     lambda r:r["settlement"].update(cost=0),lambda r:r["settlement"].update(pending=True),
                     lambda r:r["experiment"].update(repeats=[]),
                     lambda r:r["difference"]["in_window"].update(queued=[[],[]])):
            changed=deepcopy(group)
            sample=next(r for r in changed["samples"] if r["accepted"])
            edit(sample)
            sample["record_sha256"]=evidence._stamp(sample)
            evidence.pair(changed)
            self.assertFalse(changed["accepted"])
        deficient=deepcopy(group)
        deficient["samples"].pop()
        evidence.pair(deficient)
        self.assertFalse(deficient["accepted"])
        dup=groups["card_event_sabotage"]
        one=next(r for r in dup["samples"] if r["scene"]["pack"].startswith("duplicate_")
                 and r["settlement"]["replies"][0]["selected"]==82)
        self.assertEqual([80],one["settlement"]["discarded"])
        self.assertEqual([7001],one["settlement"]["withheld_generated"])


if __name__=="__main__":
    unittest.main()
