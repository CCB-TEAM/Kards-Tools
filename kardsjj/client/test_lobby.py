"""Isolated deck, match, and replay tests. No account, network, or user database."""
from collections import Counter
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import collection, events, lobby, offline
from .library import Library
from .record import normalize

CODE="%%35|;;bO;5B5P5v5yEtFNjNtQzm"

def make_deck(main,reserve):
    cards={}
    for k,c in collection.catalog()["cards"].items():
        if c["nation"]==main and c["reserve"]==reserve:
            cards[k]=min(c["limit"],39-sum(cards.values()))
            if sum(cards.values())==39:
                break
    return dict(main=main,ally=2 if main==1 else 1,cards=cards)

def own(db,d):
    collection.accept(db,{"cards":{k:[n,0] for k,n in d["cards"].items()}})

class LobbyTest(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=folder.name
        self.lib=Library(self.path)
        self.addCleanup(lambda:self.lib.close())
        self.v=self.lib.request({})

    def act(self,op,**params):
        self.v=self.lib.request(dict(id=self.v["id"],rev=self.v["rev"],op=op,**params))
        return self.v

    def test_jp_pl_fixed_training_preset_is_isolated_and_has_opening_odds(self):
        from .offline import train
        d=collection.decode(train.JP_CODE.read_text("utf8"))
        self.assertEqual((d["main"],d["ally"],len(d["cards"]),sum(d["cards"].values())),(3,8,22,39))
        self.assertEqual(collection.encode(**d),train.JP_CODE.read_text("utf8").strip())
        opening=train.setup(train.JP_CODE.read_text("utf8"))
        self.assertEqual(opening["factions"],dict(main=["Japan","Britain"],ally=["Poland",""]))
        before=self.lib.request(dict(op="lobby"))["decks"]
        for override in [dict(queue="ranked"),dict(battleCode="ABCD"),dict(cards=["test"]),dict(deck="x")]:
            with self.assertRaisesRegex(ValueError,"本机测试"):
                self.act("local-start",preset="jp-pl",**override)
        self.act("local-start",preset="jp-pl")
        self.assertIn("日波自残",self.v["title"])
        p=offline.load(self.lib.db,self.v["id"],0)
        self.assertEqual(sorted(opening["left_deck"]),p["roster"])
        self.assertEqual(p["state"]["battle"]["ally_factions"],["Poland",""])
        self.assertEqual(self.lib.request(dict(op="lobby"))["decks"],before)
        self.act("mode",mode="public")
        state=self.v["state"]
        seen=Counter(c["key"] for c in state["cards"] if c["side"]=="my" and c["zone"]=="hand")
        seen.update({r["card"]["key"]:r["count"] for r in state["drawCards"]})
        self.assertEqual(seen,Counter(opening["left_deck"]))

    def test_trained_automation_is_pinned_and_public_odds_hide_order(self):
        from .offline import train
        model=dict(version=train.VERSION,played=24,updates=23,weights=[0.1]*18,test={})
        with patch.object(train,"read",return_value=model):
            with self.assertRaisesRegex(ValueError,"训练策略已更新"):
                self.act("local-start",nation="德国",trained=True,episodes=10)
            self.act("local-start",nation="德国",trained=True,episodes=24)
        self.assertIn("24 局",self.v["local"]["strategy"])
        original=offline.load(self.lib.db,self.v["id"],0)
        self.assertTrue(original["policy_used"])
        self.act("local-ai")
        self.assertIn("自训策略",self.v["rows"][0]["label"])
        self.assertEqual(offline.load(self.lib.db,self.v["id"],1)["learner"],original["learner"])
        self.act("mode",mode="public")
        s=self.v["state"]
        self.assertEqual(sum(x["count"] for x in s["drawCards"]),s["counts"]["my"]["deck"])
        self.assertFalse(any(c["zone"]=="deck" for c in s["cards"]))
        self.assertNotIn("strategy",self.v["local"])

    def test_trained_policy_never_loops_on_armed_countermeasure(self):
        w=[0.1]*18
        frame=offline.run(dict(setup=dict(left_deck=["card_event_careless_talk"]*15,
                             right_deck=offline.deck("英国"),headquarters=list(offline.HQ.values()),
                             rng_profile="client",seed=80000001),policy=w))
        chosen=frame["legal"][frame["best"]]
        self.assertEqual(chosen["cmd"]["kind"],"deploy")
        nxt=offline.run(dict(state=frame["state"],play=chosen,policy=w))
        self.assertTrue(any(a["cmd"]["kind"]=="deploy" for a in nxt["legal"]))
        self.assertEqual(nxt["legal"][nxt["best"]]["cmd"]["kind"],"end_turn")

    def test_recheck_inventory_and_scope(self):
        scope="c"*32
        d=collection.decode(CODE)
        with self.lib.tools.ledger(scope,create=True) as db:
            own(db,d)
        key=self.lib.request(dict(op="collection-import",scope=scope,title="独立档案",code=CODE))["decks"][0]["key"]
        play=dict(deck=key,version=1,queue="ranked")
        with self.assertRaisesRegex(ValueError,"档案"):
            self.act("local-start",**play)
        self.assertEqual(self.lib.request(dict(op="lobby",scope=scope))["decks"][0]["reason"],"")
        with self.lib.tools.ledger(scope) as db:
            collection.accept(db,{"cards":{"bO":[0,0]}})
        with self.assertRaisesRegex(ValueError,"缺少"):
            self.act("local-start",scope=scope,**play)
        with self.lib.tools.ledger(scope) as db:
            own(db,d)
        self.lib.request(dict(op="collection-save",scope=scope,title="新版",key=key,version=1,**d))
        with self.assertRaisesRegex(ValueError,"更新"):
            self.act("local-start",scope=scope,**play)
        with self.assertRaisesRegex(ValueError,"模式"):
            self.act("local-start",scope=scope,deck=key,version=2,queue="tournament")
        self.act("local-start",scope=scope,deck=key,version=2,queue="ranked")
        self.assertEqual(self.v["games"][0]["match"]["revision"],2)

    def test_reserve_and_all_headquarters(self):
        for i in range(1,6):
            with self.subTest(main=i):
                d=make_deck(i,i==1)
                with self.lib.db:
                    own(self.lib.db,d)
                key=self.lib.request(dict(op="collection-save",title="练习",**d))["decks"][0]["key"]
                if i==1:
                    for mode in ("ranked","casual"):
                        with self.assertRaisesRegex(ValueError,"经典"):
                            self.act("local-start",queue=mode,deck=key,version=1)
                self.act("local-start",deck=key,version=1,queue="classic" if i==1 else "casual")
                self.assertEqual(self.v["state"]["my"]["nation"],lobby.NATIONS[i])
                self.assertEqual(self.v["state"]["my"]["hqName"],("","但泽","亚历山大港","特鲁克","斯大林格勒","谢尔堡")[i])
                actual=Counter(c["key"] for c in self.v["state"]["cards"] if c["owner"]=="my")
                self.assertEqual(actual,{lobby.definitions()[k]:v for k,v in d["cards"].items()})

    def test_match_reopen_replay_without_engine(self):
        with self.lib.db:
            own(self.lib.db,collection.decode(CODE))
        deck=self.lib.request(dict(op="collection-import",title="自选",code=CODE))["decks"][0]
        with patch('client.offline.secrets.randbelow',return_value=322):
            self.act("local-start",deck=deck["key"],version=1,queue="classic")
        game=self.v["id"]
        states=[self.v["state"]]
        for i in range(160):
            if self.v["state"]["winner"]:
                break
            if not i or any(a["type"]=="select" and len(a.get("candidates",[]))>=3 for a in self.v["options"]):
                self.act("local-play",index=self.v["local"]["best"])
            else:
                self.act("local-ai")
            states.append(self.v["state"])
        final=self.v
        self.assertTrue(final["state"]["winner"])
        self.assertTrue(final["games"][0]["match"]["auto"])
        log=self.lib.request(dict(op="export",id=game,rev=final["rev"]))
        self.assertEqual(log["events"][0]["driver"],"手动")
        self.assertTrue(any(e["generated"] for e in log["events"]))
        self.assertTrue(any(e["random"] for e in log["events"]))
        self.assertTrue(any(e.get("takeover") for e in log["events"]))
        choices=[e["decision"] for e in log["events"] if e["action"]=="select"]
        self.assertTrue(any(len(o["candidates"])>=3 for o in choices))
        self.assertTrue(any("热浪" in o["candidates"] for o in choices))
        for opt in choices:
            self.assertIn(opt["candidates"][opt["choice"]],opt["label"])
            self.assertNotIn("card_event_",opt["label"])
        self.lib.close()
        self.lib=Library(self.path)
        with patch('client.offline.run',side_effect=AssertionError("回放不能执行内核")):
            self.assertEqual(self.lib.request({})["state"],states[-1])
            self.assertEqual(self.act("replay",key=game)["state"],states[0])
            for n in range(1,len(states)):
                self.assertEqual(self.act("seek",cursor=n)["state"],states[n])
            self.assertEqual(self.v["rows"],final["rows"])
            self.act("mode",mode="public")
            self.act("replay",key=game)
            self.assertNotIn("result",self.v["games"][0]["match"])
            self.assertTrue(all(not row["changes"] for row in self.v["rows"]))
            self.act("mode",mode="full")
            self.act("import",data=log)
            self.assertNotIn("local",self.v)
            self.assertEqual(self.act("seek",cursor=len(states)-1)["state"],states[-1])
            self.assertEqual(self.v["games"][0]["match"],final["games"][0]["match"])
        log["events"][3]["state"]["my"]["hq"]+=1
        self.assertEqual(normalize(log)["issue"]["index"],4)

    def test_schedule_without_network(self):
        sentence="Friday, December 11 at 12:00 UTC until Sunday, December 13 at 18:00 UTC"
        self.assertEqual(events.window(sentence,2026)["end"],events.ARCHIVE[0]["end"])
        self.assertFalse(events.window("Check in on Friday",2026))
        with patch("client.events.read",side_effect=OSError) as fetch:
            self.assertFalse(self.lib.request(dict(op="schedule"))["live"])
            fetch.assert_not_called()
            self.assertFalse(self.lib.request(dict(op="schedule",refresh=True))["live"])
            fetch.assert_called_once_with("")

    def test_builtin_replay_is_read_only_and_reused(self):
        with patch('client.offline.run',side_effect=AssertionError("示例仅使用对局帧")):
            v=self.act("demo-replay")
            self.assertFalse(v.get("issue"))
            self.assertEqual(len(v["rows"]),70)
            self.assertIn("蓝天 / 薄雾 / 狂风"," ".join(v["rows"][55]["changes"]))
            self.assertIn("接管 · 手动",v["rows"][55]["changes"])
            self.assertIn("热浪",v["rows"][56]["label"])
            with self.assertRaisesRegex(ValueError,"不接受"):
                self.act("append",event={})
            self.assertTrue(self.act("seek",cursor=70)["state"]["winner"])
            self.assertEqual(self.act("demo-replay")["cursor"],0)
            self.assertEqual(self.v["id"],v["id"])
            self.assertEqual(len(self.v["games"]),2)
