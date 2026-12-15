"""Check the independent cash, entry, observer and withholding proofs."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from kards_rules import alignment, entry_observers as observers, inventory
from kards_rules.entry_observers import receipts, evidence, fixtures as fx
from kards_rules.storage import digest


REPORT=ROOT/"data/kards-rules/27198077/27198077-3dfe4458af1511dbc113/report.json"
LOCAL=bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
           and (alignment.HOME/"KLink.Bot").is_dir())




class EntryRoute(unittest.TestCase):
    def test_candidates_require_generated_entry(self):
        card=dict(official_id="ok",compiled=True,grade="red",entries={fx.ENTER:10,fx.OTHER:40})
        cards=[card,dict(card,entries={fx.OBSERVE:2}),dict(card,entries={fx.PLAY:10}),dict(card,compiled=False),
               dict(card,official_id=None),dict(card,executable=True),dict(card,grade="yellow")]
        self.assertEqual({fx.ENTER,fx.OTHER},fx.entries(card))
        self.assertEqual(["0","1"],fx.candidates({str(i):v for i,v in enumerate(cards)}))
        self.assertFalse(fx.matches(dict(entries=None)))

    def test_interchanged_event_is_rejected_before_execution(self):
        scene=dict(event=fx.ENTER,dealer=31,mode="entry",enabled=True,pack="OnEnterPlay:normal")
        pred=dict(family="same_name")
        for item in (dict(source=22),dict(name=fx.OTHER),dict(target=22),dict(args=[6])):
            signal=dict(kind="event",source=31,target=31,name=fx.ENTER,args=[1])
            signal.update(item)
            row=dict(scene=scene,acted=True,trace=[signal],output_frames=[],windows=[])
            with self.assertRaisesRegex(ValueError,"wrong_subject_or_method"):
                receipts._sequence(row,pred)

    def test_companion_uses_separate_entrant_and_observer(self):
        pred=dict(family="companion")
        scene=dict(event=fx.OTHER,dealer=22,pack="OnOtherCardEnterPlay:normal")
        self.assertEqual([(fx.ENTER,22,22,[1]),(fx.OTHER,31,22,[22,1])],list(receipts._signals(scene,pred)))
        scene["pack"]="OnOtherCardEnterPlay:different"
        self.assertEqual([(fx.OTHER,31,22,[22,1])],list(receipts._signals(scene,pred)))

    def test_failed_scalar_trials_do_not_clear_original_warning(self):
        row=dict(missing=[dict(fn=fx.MAKE)],diagnostics=["[!] MakeVeteran 返回 null，输出槽未写入"])
        with self.assertRaisesRegex(ValueError,"incomplete_output_trials"):
            receipts.repair(row,[],{},{})
        with self.assertRaisesRegex(ValueError,"unknown_warning"):
            receipts.repair(dict(row,diagnostics=[]),[],{},{})


@unittest.skipUnless(LOCAL,"requires the local archived build and offline kernel")
class CurrentBuild(unittest.TestCase):
    def test_mirrored_entry_callbacks_with_controls(self):
        source=json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM)!=source["build"]:
            raise unittest.SkipTest("local build changed")
        before=digest(source["cards"])
        rows={r["id"]:r for r in source["cards"]}
        result=observers.observe(source["cards"],source["catalog"],source["helpers"],seed=27198077)
        self.assertEqual(before,digest(source["cards"]))
        self.assertEqual(result["driver_sha256"],observers.context_info()["driver_sha256"])
        self.assertEqual(result["summary"],observers.summary(result))
        for k,v in dict(tested=14,cases=76,effect_cards=6,accepted=22,mirrors=11,negative=54,denied=16,
                        joint=4,synthetic_grants=2,methods={fx.OBSERVE:2,fx.ENTER:12,fx.OTHER:8},
                        promoted=12,suppressed=16,drawn=4,issues={},incomplete={}).items():
            self.assertEqual(v,result["summary"][k],k)
        groups=json.loads(json.dumps(result["groups"]))
        self.assertEqual("47fe448988c8f61f663058d6036ae3aabed3e8b42af84baf9286d5f6c00eeef2",digest(groups))
        for n,g in groups.items():
            copy=deepcopy(g)
            evidence.pair(copy)
            self.assertEqual(digest(g),digest(copy))
            self.assertFalse(g["effect_verified"] or g["output_verified"] or g["eligible"])
            for sample in g["samples"]:
                if sample["accepted"]:
                    evidence.validate(sample,rows[n])
        def group(family):
            return next(g for g in groups.values() if g["accepted"] and g["predicate"]["family"]==family)
        def first(family,pack="normal",event=None):
            return next(s for s in group(family)["samples"] if s["scene"]["pack"].endswith(":"+pack)
                        and (event is None or s["scene"]["event"]==event))
        exp=first("low_cap")["experiment"]
        self.assertEqual(2,len(exp["active"]["returns"]))
        self.assertEqual(1,len(exp["play_only"]["returns"]))
        self.assertEqual(exp["active"]["after_sha256"],exp["play_only"]["after_sha256"])
        self.assertNotEqual(exp["active"]["after_sha256"],exp["control"]["after_sha256"])
        self.assertEqual(4,first("low_cap")["settlement"]["cost"])
        self.assertTrue(first("low_cap","at_cap")["negative_verified"])
        self.assertEqual([31,22],first("companion",event=fx.ENTER)["settlement"]["upgraded"])
        self.assertEqual([22,31],first("companion",event=fx.OTHER)["settlement"]["upgraded"])
        self.assertEqual([22],first("companion",event=fx.OTHER)["settlement"]["other_upgraded"])
        self.assertEqual([61],first("mobilized")["settlement"]["drawn"])
        self.assertEqual([62],first("mobilized","reversed")["settlement"]["drawn"])
        self.assertTrue(first("headquarters_tag","wrong")["negative_verified"])
        self.assertEqual(4,len(first("same_name","split_line")["settlement"]["suppressed"]))
        for family,edit in (
                ("mobilized",lambda s:s["settlement"].update(drawn=[62])),
                ("mobilized",lambda s:s["target"].update(method=6)),
                ("headquarters_tag",lambda s:s["settlement"].update(giver=1)),
                ("same_name",lambda s:s["settlement"].update(suppressed=[31])),
                ("same_name",lambda s:s["experiment"]["active"].update(registration="")),
                ("companion",lambda s:s["settlement"].update(other_upgraded=[])),
                ("companion",lambda s:s["experiment"]["control"].update(trials=[])),
                ("low_cap",lambda s:s["experiment"].pop("play_only")),
                ("low_cap",lambda s:s["target"].update(joint=False)),
                ("low_cap",lambda s:s["settlement"].update(cost=6))):
            changed=deepcopy(group(family))
            sample=next(s for s in changed["samples"] if s["accepted"])
            edit(sample)
            sample["record_sha256"]=evidence._stamp(sample)
            evidence.pair(changed)
            self.assertFalse(changed["accepted"],family)
        changed=deepcopy(group("companion"))
        changed["samples"].pop()
        evidence.pair(changed)
        self.assertFalse(changed["accepted"])


if __name__=="__main__":
    unittest.main()
