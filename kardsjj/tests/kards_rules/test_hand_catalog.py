"""The isolated and actual selectors must agree under both reserve projections."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys
import unittest


ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from kards_rules import alignment, hand_catalog as catalog, inventory
from kards_rules.hand_catalog import check, discard, evidence, fixtures as fx
from kards_rules.storage import digest


REPORT=ROOT/"data/kards-rules/27198077/27198077-74fe79d620821c5f2c46/report.json"
LOCAL=bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
           and (alignment.HOME/"KLink.Bot").is_dir())


class AuditBoundaries(unittest.TestCase):
    def test_only_current_response_and_pool_dependencies(self):
        r=dict(entries={fx.PLAY:10,fx.ANSWER:15},dependencies=[fx.ACTIVE,"selectCardToDraw"])
        self.assertTrue(fx.matches(r))
        self.assertTrue(fx.matches(dict(r,dependencies=[fx.ACTIVE,discard.REQUEST])))
        self.assertFalse(fx.matches(dict(r,dependencies=[fx.ACTIVE])))
        self.assertFalse(fx.matches(dict(r,dependencies=["selectCardToDraw"])))
        self.assertFalse(fx.matches(dict(r,entries={fx.PLAY:10})))

    def test_same_pick_does_not_prove_identical_pool(self):
        a=dict(choices=[dict(pool_sha256="a",count=12)],selected=[dict(name="item")])
        b=dict(choices=[dict(pool_sha256="b",count=12)],selected=[dict(name="item")])
        sensitivity=evidence.sensitivity(a,b)
        self.assertTrue(sensitivity["list_changed"])
        self.assertFalse(sensitivity["result_changed"])
        b["selected"][0]["name"]="different"
        self.assertTrue(evidence.sensitivity(a,b)["result_changed"])

    def test_request_requires_an_actual_queue_increment_and_a_bound_integer_pin(self):
        fn=discard.REQUEST
        original=dict(scene=dict(variant="original"),missing=[fn+"@12"],pins=[],patches=[],
                      addresses=[dict(pc=12,fn=fn)],after=dict(credits=0,paid=True))
        program=dict(steps=[dict(i=12,bo=12,fn=fn,outs=[dict(param=1,slot="request")])])
        patched=dict(original,scene=dict(variant="low"),missing=[],
                     pins=[dict(fn=fn,pc=12,slot="request",source=31,stored=0,matched=True)],
                     patches=[dict(fn=fn,source=31,before=0,after=1,value=0,original_null=True)])
        helper=dict(selection_output=True)
        self.assertEqual("deferred_request",check._patches(original,patched,None,program,[],helper)[0]["basis"])
        for edit in (lambda r:r["patches"][0].update(after=0),
                     lambda r:r["pins"][0].update(stored=False),
                     lambda r:r["pins"][0].update(matched=False),
                     lambda r:r["after"].update(credits=1)):
            altered=deepcopy(patched)
            edit(altered)
            with self.assertRaises(ValueError):
                check._patches(original,altered,None,program,[],helper)



@unittest.skipUnless(LOCAL,"requires an archived, matching client and the independent local kernel")
class CurrentSnapshot(unittest.TestCase):
    def test_dual_source_and_callback_differences(self):
        prior=json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM)!=prior["build"]:
            raise unittest.SkipTest("archived client differs")
        original=digest(prior["cards"])
        lookup={r["id"]:r for r in prior["cards"]}
        result=catalog.observe(prior["cards"],prior["catalog"],prior["helpers"],seed=27198077)
        self.assertEqual(original,digest(prior["cards"]))
        self.assertEqual(catalog.context_info()["driver_sha256"],result["driver_sha256"])
        self.assertEqual(catalog.summary(result),result["summary"])
        for k,v in dict(tested=9,cases=88,effect_cards=3,accepted=36,negative=12,mirrors=18,replayed=88,
                        paid=76,different_lists=42,changed_selections=28,confirmed_changed_selections=20,
                        official_client_differences=199,tag_sensitive=18,replies=94,isolated=40,incomplete={}).items():
            self.assertEqual(v,result["summary"][k],k)
        groups=result["groups"]
        self.assertEqual("745b21df6f8dc4943fe29cd1dee42e4da7cd88c57f1487821008f57fe6871f34",digest(groups))
        for n,g in groups.items():
            mirrored=deepcopy(g)
            evidence.pair(mirrored)
            self.assertEqual(digest(g),digest(mirrored))
            for sample in g["samples"]:
                self.assertFalse(sample["effect_verified"] or sample["eligible"] or sample["output_verified"])
                if sample["accepted"]:
                    self.assertFalse(sample["issues"])
                    evidence.validate(sample,lookup[n])
                if any(x.get("unknown") for x in sample["settlement"].get("choices",[])):
                    self.assertFalse(sample["accepted"])
        self.assertFalse(groups["card_event_bpf"]["accepted"])
        self.assertEqual(8,groups["card_event_experimental_flight"]["accepted_count"])
        self.assertEqual(12,groups["card_event_pams"]["accepted_count"])
        self.assertEqual(16,groups["card_event_pilot_escape"]["accepted_count"])
        group=groups["card_event_experimental_flight"]
        for edit in (lambda s:s["settlement"]["client"]["effects"].update(discarded=31),
                     lambda s:s["settlement"]["selected"][0].update(created_id=55),
                     lambda s:s["settlement"]["choices"][0].update(unknown=["card"]),
                     lambda s:s["settlement"]["client"]["choices"][0].update(offered=[]),
                     lambda s:s["settlement"].update(cost=0),lambda s:s.update(experiment=[])):
            changed=deepcopy(group)
            item=next(r for r in changed["samples"] if r["accepted"])
            edit(item)
            item["record_sha256"]=evidence._stamp(item)
            evidence.pair(changed)
            self.assertFalse(changed["accepted"])
        broken=deepcopy(group)
        broken["samples"]=[s for s in broken["samples"] if not s["negative_verified"]]
        broken["cases_sha256"]=digest([s["scene"] for s in broken["samples"]])
        evidence.pair(broken)
        self.assertFalse(broken["accepted"])


if __name__=="__main__":
    unittest.main()
