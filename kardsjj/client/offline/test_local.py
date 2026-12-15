"""Smoke tests use a separate SQLite library. No live game, accounts or services."""
import json
import unittest
from tempfile import TemporaryDirectory
from client import offline
from client.library import Library
from client.record import normalize
from client.klink.export_frames import demo


class OfflineTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=temp.name
        self.lib=Library(temp.name)
        self.addCleanup(lambda: self.lib.close())

    def start(self,seed):
        with self.lib.db:
            offline.start(self.lib,"德国",seed)
        self.v=self.lib.request({})

    def act(self,op,**params):
        self.v=self.lib.request(dict(id=self.v["id"],rev=self.v["rev"],op=op,**params))

    def test_manual_and_restart(self):
        self.start(123)
        orig=self.v
        self.assertEqual(len(orig["state"]["cards"]),78)
        for pos in (0,1):
            self.assertEqual(orig["options"][pos]["type"],"deploy")
        with self.assertRaises(ValueError):
            self.act("local-play",index=-1)
        self.act("local-play",index=0)
        self.assertEqual(self.v["state"]["my"]["hqSlot"],1)
        stale=dict(id=orig["id"],rev=orig["rev"],op="local-ai")
        with self.assertRaises(ValueError):
            self.lib.request(stale)
        self.act("mode",mode="public")
        self.assertNotIn("seed",self.v["local"])
        self.assertNotIn("best",self.v["local"])
        self.assertFalse(any(c["zone"]=="deck" or c["side"]=="enemy" and c["zone"]=="hand"
                             for c in self.v["state"]["cards"]))
        self.act("local-play",index=next(i for i,a in enumerate(self.v["options"]) if a["type"]=="end"))
        self.assertEqual(self.v["state"]["active"],"enemy")
        with self.assertRaises(ValueError):
            self.act("local-play",index=0)
        self.act("local-ai")
        self.lib.close()
        self.lib=Library(self.home)
        self.assertEqual(self.v["state"],self.lib.request({})["state"])
        self.act("mode",mode="full")
        self.act("seek",cursor=1)
        with self.assertRaises(ValueError):
            self.act("local-ai")
        self.act("fork")
        self.act("local-ai")
        self.assertEqual(self.v["cursor"],2)
        self.act("back")
        self.assertEqual(self.v["id"],orig["id"])
        self.assertEqual(len(self.v["rows"]),3)

    def test_deferred_win_and_review(self):
        self.start(177)
        passed=None
        for _ in range(180):
            if self.v["state"]["winner"]:
                break
            if passed is None and self.v["analysis"]["verified"]:
                passed=self.v["cursor"]
                self.act("local-play",index=next(i for i,a in enumerate(self.v["options"]) if a["type"]=="end"))
            else:
                self.act("local-ai")
        self.assertIsNotNone(passed)
        self.assertTrue(self.v["state"]["winner"])
        self.assertIn(passed,[x["cursor"] for x in self.v["review"]["missed"]])
        original=self.v
        self.assertNotIn("issue",normalize(self.lib.request(dict(op="export",id=self.v["id"],rev=self.v["rev"]))))
        self.act("seek",cursor=passed)
        self.act("route")
        self.assertNotEqual(original["id"],self.v["id"])
        self.act("seek",cursor=len(self.v["rows"]))
        self.assertEqual(self.v["state"]["winner"],"my")
        self.act("back")
        self.act("seek",cursor=len(original["rows"]))
        self.assertEqual(self.v["state"],original["state"])

    def test_klink_probe(self):
        a,b=demo()
        opening=a['starting_info']['match_and_starting_data']['starting_data']
        for side,faction in [('left','Germany'),('right','Britain')]:
            opening['location_card_'+side]['faction']=faction
        for cs in opening.values():
            for c in cs if type(cs)==list else [cs]:
                c['is_gold']=False
        frames=offline.run(dict(opening=opening,**b))
        expected=json.loads((offline.ROOT/'client/klink/example.json').read_bytes())
        errors=[]
        for step,(s,k) in enumerate(zip(frames,[expected["initial"]]+[e["state"] for e in expected["events"]],strict=True)):
            def check(field,a,b):
                if a!=b: errors.append((step,field,a,b))
            check("turn",s["turn"],k["turn"])
            check("active",s["active"],"left" if k["active"]=="my" else "right")
            for i,side in enumerate(("my","enemy")):
                who=["left","right"][i]
                pl=s["players"][i]
                check(side+" credits",(pl["kredits"],pl["max_kredits"]),(k[side]["credits"],k[side]["limit"]))
                own=[c for c in s["cards"] if c["side"]==who]
                hq=next(c for c in own if c["definition"].startswith("card_location_"))
                check(side+" hq",hq["defense"],k[side]["hq"])
                check(side+" hqSlot",s["battle"]["positions"][str(hq["id"])],k[side]["hqSlot"])
                for zone in ["deck","hand","support","front","discard"]:
                    cards=[c for c in own if c["zone"]==zone and c!=hq]
                    order=lambda c:pl["deck"].index(c["id"]) if zone=="deck" else s["battle"]["positions"][str(c["id"])]
                    actual=[(str(c["id"]),c["definition"],c["attack"],c["defense"],bool(c.get("script",{}).get('gotcha_activated'))) for c in sorted(cards,key=order)]
                    wanted=[(c["id"],c["key"],c["attack"],c["defense"],c["armed"]) for c in sorted(k["cards"],key=lambda c:c["slot"]) if c["zone"]==zone and c["side"]==side]
                    check(side+" "+zone,actual,wanted)
        self.assertEqual([(i,t) for i,t,_,_ in errors],[(i,"my hand") for i in range(12,16)])
        for _,_,actual,wanted in errors:
            self.assertCountEqual(actual,wanted)
