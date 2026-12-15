"""Selection is proven separately from subscriber registration and hand order."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"scripts"))
from kards_rules import alignment, analysis, asset_registry, forecast_trials as lab, inventory, pipeline, pool, revision, static_evidence
from kards_rules.forecast_trials import fixtures as fx, evidence as ev


class NoPromotion(unittest.TestCase):
    def test_unused_result_must_not_feed_another_expression(self):
        local = {"scope":"local","var":"out"}
        step = dict(fn=fx.FUNCTION,args=[{"self":True},local],outs=[dict(param=1,slot="out")])
        self.assertTrue(fx._unused(step,[step]))
        self.assertFalse(fx._unused(step,[step,dict(cond=local)]))
        self.assertFalse(fx._unused(step,[step,dict(args=[dict(ctx=local)])]))

    def test_any_deck_notification_is_insufficient(self):
        self.assertEqual(fx.events(dict(entries={fx.HAND:1},dependencies=[])), set())
        self.assertEqual(fx.events(dict(entries={fx.ATTACK:3,fx.OBSERVE:12},
                                       dependencies=[fx.FUNCTION])),{fx.ATTACK,fx.OBSERVE})


@unittest.skipUnless(inventory.STEAM.is_file() and alignment.HOME.is_dir(),"requires local offline inputs")
class ForecastChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest,home = inventory.STEAM,alignment.HOME
        if inventory._build(manifest)!=revision.BASE:
            raise unittest.SkipTest("requires reviewed build")
        inv = asset_registry.augment(inventory.scan(), manifest)
        index, _ = alignment.load_index()
        reference = static_evidence.load_reference(home)
        helpers = pipeline.helper_status(manifest)
        rows = {}
        for item in inv["cards"]:
            if not item.get("official_id"):
                continue
            record = inventory.read_record(item,manifest)
            row = dict(item,extracted=True,static=analysis._profile(item,record,reference))
            row["compiled"] = False
            # Select participants by shared metadata only. Other cards are
            # projected as static entries, never executed as missing effects.
            old = index.get(item["id"],{})
            if any(step.get("fn")==fx.FUNCTION for step in old.get("steps",())) or (
                    fx.OBSERVE in old.get("entrypoints",{}) or
                    row["category"]=="spawnable" and row["cost"]==0 and row["kind"]=="order"):
                row.update(analysis.inspect_card(item,manifest,index,helpers=helpers,static_reference=reference))
            rows[row["id"]] = row
        db = pool.build_pool(list(rows.values()),inv["catalog"],home=home)
        cls.rows = rows
        targets = sorted(k for k,r in rows.items() if r["compiled"] and fx.events(r))
        cls.data = fx.prepare(rows,db,targets,helpers,manifest,index,home)
        samples,_,cls.restores = lab._execute(home,cls.data,27198077)
        cls.groups = {name:dict(samples=[]) for name in targets}
        for s in samples:
            cls.groups[s["scene"]["name"]]["samples"].append(s)
        for g in cls.groups.values():
            ev.pair(g)
        cls.samples = samples

    def test_all_three_choices_and_both_sides_replay(self):
        self.assertEqual(len(self.data["offer"]["anchors"]),8)
        self.assertEqual(len(self.groups),10)
        self.assertTrue(all(not s["issues"] for s in self.samples))
        positive = [s for s in self.samples if s["accepted"]]
        self.assertEqual(Counter(s["scene"]["event"] for s in positive),
                         {fx.HAND:48,fx.ATTACK:6,fx.OBSERVE:12})
        self.assertEqual(len(self.samples),136)
        for sample in positive:
            ev.validate(sample,self.rows[sample["scene"]["name"]])
            self.assertFalse(sample["eligible"] or sample["output_verified"])
            self.assertFalse(sample["settlement"]["autoplay_verified"])
        self.assertEqual(sum(s["settlement"]["slot_sensitive"] for s in positive),12)
        self.assertTrue(any(fx.OBSERVE in values for values in self.restores.values()))

    def test_one_bad_choice_retracts_complete_set(self):
        group = deepcopy(next(g for g in self.groups.values() if len(g["samples"])==12))
        sample = next(s for s in group["samples"] if s["accepted"])
        sample["settlement"]["choice"] = "outside"
        with self.assertRaises(ValueError):
            ev.validate(sample,self.rows[sample["scene"]["name"]])
        ev.pair(group)
        self.assertFalse(group["accepted"])

    def test_unpaid_and_wrong_side_controls_required(self):
        for kind in ("foreign","short"):
            g = deepcopy(next(g for g in self.groups.values() if all(
                x["scene"]["event"]==fx.OBSERVE for x in g["samples"])))
            control = next(s for s in g["samples"] if s["scene"][kind])
            control["negative_verified"] = False
            ev.pair(g)
            self.assertFalse(g["accepted"])

    def test_repeated_execution_has_two_real_receipts(self):
        actor = self.data["guide"]
        t = next(trial for trial in fx.scenes(self.data,0) if trial["id"]==actor
                 and not trial["observer"] and trial["index"]==2)
        results = [lab._driver.invoke(alignment.HOME,self.data["entries"],fx.arms(t),self.data["ir"])[0]["results"]
                   for _ in range(2)]
        self.assertTrue(ev.assess(t,self.data,results)["checked"])
        changed = deepcopy(results)
        changed[0][0]["watch_steps"].append(-1)
        self.assertIn("weather_repetition",ev.assess(t,self.data,changed)["issues"])
        for edit in ("choice","capacity","queue","diagnostics","typed_slot","cost"):
            bad = deepcopy(results[0])
            record = bad[0]
            if edit=="choice":
                record["offers"][0]["options"].reverse()
            elif edit=="capacity":
                bad[3]["capacity"]=record["capacity"]
            elif edit=="queue":
                record["queue"].append(100)
            elif edit=="diagnostics":
                record["diagnostics"]["unknown"]=1
            elif edit=="typed_slot":
                record["writes"][-1]["slot"]="not_the_output"
            else:
                record["cost"]+=1
            with self.subTest(edit=edit):
                self.assertFalse(ev.assess(t,self.data,[bad,bad])["checked"])
