"""Decision estimates must be paired, private to a view, and safe to replay."""
from copy import deepcopy
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from . import forecast,offline
from .library import Library
from .record import dump


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib=Library(self.tmp.name)
        self.addCleanup(lambda:self.lib.close())
        with self.lib.db:
            self.key=offline.start(self.lib,"德国",333)
        self.v=self.lib.request({})

    def body(self,op,**kwargs):
        args=dict(id=self.v["id"],rev=self.v["rev"],cursor=self.v["cursor"],mode=self.v["mode"],op=op)
        args.update(kwargs)
        return args

    def act(self,op,**kwargs):
        self.v=self.lib.request(self.body(op,**kwargs))
        return self.v

    def test_hidden_cards_order_seed_and_evaluation_do_not_affect_public(self):
        p=offline.load(self.lib.db,self.key,0)
        before=dump(p)
        q=deepcopy(p)
        q["state"]["players"][0]["deck"].reverse()
        q["state"]["players"][1]["deck"].reverse()
        q["state"]["seed"]=710
        q["state"]["battle"]["client_random"]["seed"]=9123
        q["state"]["battle"]["history"]={"private":"SECRET"}
        q["best"]=len(q["legal"])-1
        q["search"]={"win":True}
        for c in q["state"]["cards"]:
            if c["side"]=="right" and c["zone"]=="hand":
                c.update(definition="card_unit_spitfire",script={"gotcha_activated":1})
                q["details"][str(c["id"])]["title"]="SECRET"
        samples=[]
        for packet in (p,q):
            state=offline.project(packet)
            inputs=forecast.public_input(packet,state,p["roster"])
            self.assertNotIn("SECRET",dump(inputs))
            self.assertFalse(any(c["zone"]=="deck" or (c["zone"]=="hand" and c["side"]=="right")
                                 for c in inputs["state"]["cards"]))
            samples.append((inputs,forecast.calculate(packet,state,"public",p["roster"],12)))
        self.assertEqual(samples[0],samples[1])
        self.assertFalse(samples[0][1]["verified"])
        self.assertEqual(before,dump(p))

    def test_washed_copy_enters_public_estimate_only_after_disclosure(self):
        from .draws import ledger
        p=offline.load(self.lib.db,self.key,0)
        start=offline.project(p)
        template=next(c for c in start["cards"] if c["side"]=="my" and c["zone"]=="hand")
        shown,washed=deepcopy(start),deepcopy(start)
        key="card_unit_gladiator"
        for state,zone in ((shown,"hand"),(washed,"deck")):
            slot=sum(c["side"]=="my" and c["zone"]==zone for c in start["cards"])
            state["cards"].append(dict(template,id="8888",zone=zone,key=key,slot=slot))
        pack=dict(initial=start,events=[dict(state=shown),dict(state=washed)])
        known,_=ledger(pack,2,washed,True)
        def model(cards):
            return forecast.public_input(p,washed,p["roster"],list(cards.values()))["unknown"]["mine"]
        self.assertEqual(model(known).count(key),1)
        self.assertEqual(model(known),sorted(known.values()))
        hidden,_=ledger(dict(initial=start,events=[dict(state=washed),dict(state=shown)]),1,washed,True)
        self.assertNotIn(key,model(hidden))

    def test_both_modes_and_driver_commit_use_distinct_rows(self):
        report=self.lib.request(self.body("forecast"))
        self.assertEqual(len(report["rows"]),len(self.v["options"]))
        for row in report["rows"]:
            self.assertEqual(row["completed"],row["wins"]+row["draws"]+row["losses"])
            self.assertEqual(report["samples"],row["completed"]+row["limited"]+row["failed"])
        self.act("mode",mode="public")
        self.assertNotIn("forecast",self.v)
        with self.assertRaises(ValueError):
            self.act("local-ai",useForecast=True)
        other=self.lib.request(self.body("forecast"))
        self.assertEqual(other["mode"],"public")
        self.assertNotEqual(other["rows"],report["rows"])
        with self.assertRaises(ValueError):
            self.act("local-ai",useForecast=True,mode="full")
        with self.assertRaises(ValueError):
            self.act("local-ai",useForecast=True,expectedBest=-1)
        self.act("local-ai",useForecast=True)
        event=self.lib.current()[3]["events"][0]
        self.assertEqual(event["playedIndex"],other["best"])
        self.assertEqual(event["model"]["mode"],"public")
        self.assertEqual(event["driver"],"托管")
        self.assertEqual(self.v["trend"][0]["rate"],other["rows"][0]["rate"])
        self.lib.close()
        self.lib=Library(self.tmp.name)
        self.act("replay",key=self.key)
        self.assertEqual(self.v["forecast"],other)
        self.assertNotIn("recordedAction",self.v)
        self.assertFalse(self.v["trend"])
        self.act("mode",mode="full")
        self.assertEqual(self.v["forecast"],report)
        self.assertEqual(self.v["recordedAction"],other["best"])
        log=self.lib.request(self.body("export"))
        with patch("client.offline.run",side_effect=AssertionError("cache miss")):
            self.assertEqual(self.lib.request(self.body("forecast")),report)
            self.act("import",data=log)
            self.assertTrue(self.v["forecast"]["archived"])
            self.assertNotIn("canForecast",self.v)
            self.act("mode",mode="public")
            self.assertEqual(self.v["forecast"]["rows"],other["rows"])
            log["events"][0]["forecasts"]["public"]["rows"][0]["label"]="HIDDEN"
            self.act("import",data=log)
            self.assertNotIn("forecast",self.v)
            self.assertNotIn("HIDDEN",dump(self.v))

    def test_outdated_work_does_not_block_or_override_a_mode_change(self):
        entered,release=threading.Event(),threading.Event()
        def compute(*args):
            entered.set()
            release.wait(3)
            return dict(target=12)
        errors=[]
        body=self.body("forecast")
        def run():
            try:
                self.lib.request(body)
            except ValueError as exc:
                errors.append(str(exc))
        with patch("client.forecast.calculate",side_effect=compute):
            t=threading.Thread(target=run)
            t.start()
            self.assertTrue(entered.wait(2))
            self.act("mode",mode="public")
            release.set()
            t.join(4)
        self.assertTrue(errors and "视角" in errors[0])
        self.assertFalse(self.lib.db.execute("SELECT game FROM forecasts").fetchall())

    def test_incomplete_samples_and_verified_route(self):
        p=offline.load(self.lib.db,self.key,0)
        state=offline.project(p)
        result=[[0,0,0,9,3,0] for _ in p["legal"]]
        with patch("client.offline.run",return_value=result):
            r=forecast.calculate(p,state,"full",[],12)
            self.assertIsNone(r["best"])
            self.assertTrue(all(row["rate"] is None for row in r["rows"]))
            result[0]=[3,1,2,6,0,0]
            r=forecast.calculate(p,state,"full",[],12)
            self.assertEqual(r["rows"][0]["rate"],50)
            p.update(search={"win":True},best=1)
            r=forecast.calculate(p,state,"full",[],12)
            self.assertEqual(r["best"],1)
            self.assertTrue(r["verified"])

    def test_replay_cache_covers_every_decision_and_both_choices(self):
        self.act("demo-replay")
        self.assertIn("forecast",self.v)
        db=self.lib.db
        for n,packet in enumerate(forecast.demo()):
            for mode in forecast.MODES:
                r=forecast.read(db,self.v["id"],n,mode)
                if mode=="public" and packet["legal"][0]["cmd"]["side"]=="right":
                    self.assertIsNone(r)
                    continue
                self.assertEqual(len(r["rows"]),len(packet["legal"]))
                self.assertIsNotNone(r["best"])
        self.act("mode",mode="public")
        self.act("seek",cursor=1)
        self.assertFalse(self.v.get("canForecast"))
        with self.assertRaises(ValueError):
            self.lib.request(self.body("forecast"))
        for n in (55,56):
            self.act("seek",cursor=n)
            p=forecast.demo()[n]
            report=forecast.calculate(p,offline.project(p),"public",forecast.demo()[0]["roster"],12)
            self.assertEqual(len(report["rows"]),3)
            self.assertTrue(all(r["completed"]==12 for r in report["rows"]))
            self.assertEqual(self.v["forecast"]["rows"],report["rows"])

    def test_strategy_demo_keeps_real_action_distinct_from_hindsight(self):
        with patch("client.offline.run",side_effect=AssertionError("replay must not play a move")):
            self.act("strategy-demo")
            self.assertNotIn("local",self.v)
            self.assertIsNone(self.v["issue"])
            key=self.v["id"]
            full=self.v["forecast"]
            self.assertGreater(len(set(r["rate"] for r in full["rows"])),1)
            self.assertEqual(len({r["label"] for r in full["rows"]}),len(full["rows"]))
            actual=self.v["recordedAction"]
            self.act("mode",mode="public")
            self.assertEqual(self.v["forecast"]["best"],actual)
            self.assertNotEqual(self.v["forecast"]["rows"],full["rows"])
            self.assertNotIn("recordedAction",self.v)
            self.act("seek",cursor=len(self.v["rows"]))
            self.assertTrue(self.v["state"]["winner"])
            self.assertTrue(self.v["trend"])
            self.act("strategy-demo")
            self.assertEqual(self.v["id"],key)
            self.assertEqual(self.v["cursor"],0)
