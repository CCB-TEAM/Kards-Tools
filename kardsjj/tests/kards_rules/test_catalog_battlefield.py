"""Verify paired active/withheld executions and reject incomplete or perturbed witnesses."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import struct
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"scripts"))
from kards_rules import alignment,catalog_battlefield as engine,inventory
from kards_rules.catalog_battlefield import fixtures as fx,evidence,tables
from kards_rules.storage import digest

REPORT=ROOT/"data/kards-rules/27198077/27198077-54073f4a7c909a508fe2/report.json"
LOCAL=bool(shutil.which("dotnet") and REPORT.is_file() and inventory.STEAM.exists()
           and (alignment.HOME/"KLink.Bot").is_dir())


class Gates(unittest.TestCase):
    def test_requires_exact_surface(self):
        row=dict(official_id="a",compiled=True,grade="red",entries={fx.END:10},
                 dependencies=sorted(fx.REQUIRED|{"IsSideActive","IsLocatedOnBoard"}))
        rows=[row,dict(row,entries={fx.EVENT:2}),dict(row,dependencies=[fx.BATTLE]),
              dict(row,compiled=False),dict(row,executable=True),dict(row,official_id=None)]
        self.assertEqual(fx.candidates({str(i):r for i,r in enumerate(rows)}),["0"])

    def test_order_of_budget_permutations_is_binding(self):
        record=bytearray(struct.pack("<HiII",768,-5,0,22))
        labels=sorted(str(i) for i in range(3,25))
        for n in range(3,25):
            options=sorted([(a,b,n-a-b) for a in range(1,n) for b in range(1,n)
                            if a>=b>=n-a-b>0],reverse=True)
            record.extend(struct.pack("<IIHI",labels.index(str(n)),0,768,len(options)))
            for v in options:
                record.extend(struct.pack("<3d",*v))
        record.extend(inventory.TAG)
        self.assertEqual(406,sum(map(len,tables.parse(record).values())))
        record[-52:-4]=record[-28:-4]+record[-52:-28]
        with self.assertRaisesRegex(ValueError,"table_order_or_membership"):
            tables.parse(record)

    def test_diagnostics_cannot_be_reclassified(self):
        for k in ("error","waiting","last_pick","unsupported","unresolved","faults","gaps","stop_further_actions"):
            q=dict.fromkeys(("error","waiting","last_pick","unsupported","unresolved","faults","gaps","stop_further_actions"))
            q[k]=True
            with self.assertRaisesRegex(ValueError,"kernel_or_dependency_gap"):
                evidence._clean(q)


@unittest.skipUnless(LOCAL,"requires archived report, local client and isolated offline kernel")
class CurrentBuild(unittest.TestCase):
    def test_two_rosters_control_repetition_and_invalid_variants(self):
        source=json.loads(REPORT.read_bytes())
        if inventory._build(inventory.STEAM)!=source["build"]:
            raise unittest.SkipTest("client changed")
        before=digest(source["cards"])
        rows={r["id"]:r for r in source["cards"]}
        out=engine.observe(source["cards"],source["catalog"],source["helpers"],seed=27198077)
        self.assertEqual(before,digest(source["cards"]))
        self.assertEqual(out["driver_sha256"],engine.context_info()["driver_sha256"])
        out=json.loads(json.dumps(out))
        self.assertEqual(out["summary"],engine.summary(out))
        for k,v in dict(tested=4,cases=60,effect_cards=4,accepted=32,mirrors=16,generated=48,
                        table_reads=8,source_tags=10,negative=10,isolated=18,
                        official_client_differences=199,changed_selections=8).items():
            self.assertEqual(v,out["summary"][k],k)
        self.assertTrue(out["table"]["identity_inferred"])
        for n,g in out["groups"].items():
            copy=deepcopy(g)
            evidence.pair(copy)
            self.assertEqual(digest(g),digest(copy))
            self.assertFalse(g["eligible"] or g["effect_verified"] or g["output_verified"])
            for s in g["samples"]:
                if s["accepted"]:
                    evidence.validate(s,rows[n])
                if s["pool_test"]["result_changed"] or s["issues"]:
                    self.assertFalse(s["accepted"])
            for mutation in ("wrong_entity","overflow","wrong_draw","missing_pair","changed_repeat","no_negative"):
                forged=deepcopy(g)
                s=next(q for q in forged["samples"] if q["accepted"])
                r=s["settlement"]
                if mutation=="wrong_entity":
                    r["generated"][0]["id"]=9001
                if mutation=="overflow":
                    r["client"][0]["slot"]=r["generated"][0]["slot"]=5
                if mutation=="wrong_draw":
                    r["draws"][0]["selected"]="unrelated"
                if mutation=="missing_pair":
                    forged["samples"].remove(s)
                if mutation=="changed_repeat":
                    s["experiment"]["repeats"][1]=s["experiment"]["active"]
                if mutation=="no_negative":
                    forged["samples"]=[v for v in forged["samples"] if not v["negative_verified"]]
                s["record_sha256"]=evidence._stamp(s)
                evidence.pair(forged)
                self.assertFalse(forged["accepted"],mutation)


if __name__=="__main__":
    unittest.main()
