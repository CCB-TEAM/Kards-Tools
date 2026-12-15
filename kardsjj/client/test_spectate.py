"""Read-only spectator feed. No account, game client or external service required."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .library import Library
from .record import dump
from .spectate import board,feed


def sample():
    def card(uid,side,zone,pos,role):
        return dict(id=uid,side=side,zone=zone,position=pos,key="card_unit_tiger_i" if role!="hq" else "card_location_berlin",
                    kind=role,nation="Germany",title="DANZIG",attack=3,defense=12,cost=5,op=1,flags=["守护"])
    players=[dict(side=s,hand=1,deck=19,discard=6,kredits=2,max=7) for s in ("left","right")]
    hidden=dict(id=7,side="left",zone="support",position=0,hidden=True,key="secret_1")
    private=dict(id=8,side="left",zone="hand",position=0,key="secret_2")
    cards=[card(1,"right","support",5,"hq"),card(41,"left","support",1,"hq"),
           card(4,"right","support",1,"tank"),card(2,"right","hand",9,"tank"),hidden,private]
    events=[dict(id=32,actor="right",kind="AC",turn=7,source=4,target=41),
            dict(id=31,actor="left",kind="PC",turn=6,source=7,card="secret_1")]
    return dict(matchId=23,elapsed=42,snapshot=dict(viewer="right",active="left",turn=7,matchId=23,
                players=players,cards=cards,events=events,revision=32))


class WatchTests(unittest.TestCase):
    def test_opening_histogram_is_relative_unordered_and_validated(self):
        packet=sample()
        s=packet["snapshot"]
        pool={"card_unit_panzer_38_t":3,"card_event_dive_bombing":16}
        s["ownDeck"]=dict(viewer="right",counts=pool)
        v=board(packet)["state"]
        self.assertEqual(sum(v["knownDeck"].values()),19)
        self.assertEqual(len(v["drawCards"]),2)
        self.assertTrue(all(c["zone"]!="deck" for c in v["cards"]))
        s["ownDeck"]["counts"]=dict(reversed(list(pool.items())))
        self.assertEqual(dump(v),dump(board(packet)["state"]))
        for invalid in [dict(viewer="left",counts=pool),dict(viewer="right",counts={"secret_2":19}),
                        dict(viewer="right",counts={"card_unit_panzer_38_t":20})]:
            s["ownDeck"]=invalid
            bad=board(packet)["state"]
            self.assertNotIn("knownDeck",bad)
            self.assertNotIn("drawCards",bad)
        s["ownDeck"]=dict(viewer="right",counts={"card_unit_panzer_38_t":3,"secret_1":16})
        partial=board(packet)["state"]
        self.assertEqual(partial["untracked"],16)
        self.assertNotIn("knownDeck",partial)
        self.assertNotIn("secret_",dump(partial))

    def test_copy_shuffle_redraw_and_play_persist_in_public_replay(self):
        from .control.history import PublicReplay,read_replay
        replay=PublicReplay()
        packet=sample()
        s=packet["snapshot"]
        key="card_unit_panzer_38_t"
        s["events"]=[]
        for step,(src,dest) in enumerate([(None,"hand"),("hand","deck"),("deck","hand"),("hand","support")],1):
            s["revision"]=step
            total=19+int(dest=="deck")
            s["players"][1]["deck"]=total
            move={"side":"right","key":key,"derived":1,"from":src,"to":dest,"created":step==1}
            s["ownDeck"]=dict(viewer="right",counts={key:total},extras=[dict(key=key,derived=1)] if step==2 else [])
            s["events"].append(dict(id=step,actor="right",kind="PC",turn=7,drawChanges=[move]))
            v=board(packet)
            self.assertEqual(v["state"]["drawCards"][0]["count"],total)
            self.assertEqual(len(v["state"].get("deckExtras",[])),int(step==2))
            replay.observe(packet)
            replay.observe(packet)
        with TemporaryDirectory() as d:
            info=replay.save(Path(d),"demo",23)
            archive=read_replay(Path(d),[dict(accountId="demo",matchId=23,jjReplay=info,result="胜利")],info["key"])
        self.assertFalse(archive["gaps"])
        self.assertEqual(len(archive["frames"]),4)
        for f,text in zip(archive["frames"],["生成至手牌","洗回牌库","抽入手牌","手牌 → 支援线"]):
            self.assertEqual(len(f["rows"]),1)
            line=f["rows"][0]["changes"][0]
            self.assertEqual(line,f["rows"][0]["traces"]["衍生 #1"])
            self.assertIn(text,line)
            self.assertIn("衍生 #1 ",line)
        self.assertNotIn("secret_",dump(archive))

    def test_only_selected_seat_exposes_settlement_policy(self):
        from .control import Hub,handle
        from types import SimpleNamespace
        h=Hub()
        flags={"A":dict(target=3,completed=0,mode="games",status="running",after="continue"),
               "B":dict(target=1,completed=0,mode="single",status="running",after="end")}
        def get(path):
            if path=="dashboard":
                return dict(workers=[dict(accountId=k,currentMatchId=23) for k in flags],jj=flags)
            return sample()
        with h.attach("A",23,SimpleNamespace()),h.attach("B",23,SimpleNamespace()):
            self.assertEqual(feed(handle("A"),None,get,h)["control"]["after"],"手动结算后续排")
            self.assertEqual(feed(handle("B"),None,get,h)["control"]["after"],"本局后结束")
            self.assertNotIn("control",feed(handle("A"),None,get))
            flags["A"]["completed"]=2
            self.assertEqual(feed(handle("A"),None,get,h)["control"]["after"],"本局后结束")

    def test_public_replay_binding_and_gaps(self):
        from .control.history import PublicReplay,read_replay
        from .control.host import Pair
        from types import SimpleNamespace
        replay=PublicReplay()
        replay.observe(None)
        replay.observe(sample())
        replay.observe(sample())
        with TemporaryDirectory() as d:
            directory=Path(d)
            info=replay.save(directory,"demo",23)
            self.assertEqual(info["count"],1)
            self.assertTrue(info["gaps"])
            match=dict(accountId="demo",matchId=23,jjReplay=info,result="胜利")
            k=info["key"]
            with self.assertRaises(ValueError):
                read_replay(directory,[dict(match,accountId="other")],k)
            with self.assertRaises(ValueError):
                read_replay(directory,[dict(match,matchId=24)],k)
            lib=Library(directory)
            try:
                lib.paired=Pair(SimpleNamespace(get_data_dir=lambda:directory,get_afk_dashboard=lambda:dict(matches=[match])))
                req=dict(op="watch-replay",source="paired",key=k)
                for bad in (dict(req,source="service"),dict(req,key="../test"),dict(req,key="0"*32)):
                    with self.assertRaises(ValueError):
                        lib.request(bad)
                result=lib.request(req)
                self.assertEqual(result["frames"][0]["revision"],32)
                self.assertNotIn("secret_",dump(result))
                self.assertNotIn("control",result)
            finally:
                lib.close()

    def test_viewer_slots_order_and_mask(self):
        b=board(sample())
        s=b["state"]
        self.assertEqual((s["active"],s["my"]["hqSlot"],s["enemy"]["hqSlot"]),("enemy",1,1))
        self.assertEqual((s["counts"]["enemy"]["support"],s["counts"]["enemy"]["hidden_hand"]),(1,1))
        self.assertEqual([c["slot"] for c in s["cards"]],[0,0])
        self.assertIn("Guard",s["cards"][0]["tags"])
        self.assertNotIn("secret_",dump(b))
        self.assertEqual([r["eventId"] for r in b["rows"]],[31,32])
        self.assertEqual(b["rows"][-1]["target"],"hq")
        self.assertNotIn("actor",b["rows"][0])

    def test_no_account_or_path_from_caller(self):
        dash=dict(workers=[dict(accountId="private_A",currentMatchId=23),dict(accountId="private_B",currentMatchId=None)])
        called=[]
        def get(path):
            called.append(path)
            return dash if path=="dashboard" else sample()
        self.assertIsNone(feed("../admin",None,get)["board"])
        self.assertEqual(called,["dashboard"])
        live=feed(None,None,get)
        self.assertEqual(called[-1],"accounts/private_A/battle")
        self.assertNotIn("private_",dump(live))
        self.assertEqual(live["board"]["revision"],32)
        dash["workers"][0]["currentMatchId"]=24
        self.assertIsNone(feed(live["selected"],23,get)["board"])
        dash["workers"][0]["currentMatchId"]=None
        dash["matches"]=[dict(accountId="private_B",matchId=23,ok=True,result="胜利"),
                         dict(accountId="private_A",matchId=23,ok=True,result="战败 (XP +14)")]
        done=feed(live["selected"],23,get)
        self.assertEqual(done["result"],"战败")
        self.assertEqual(called[-1],"dashboard")
        self.assertEqual(feed(live["selected"],77,get)["result"],"")

    def test_live_and_archive_never_replace_the_open_game(self):
        with TemporaryDirectory() as folder:
            lib=Library(folder)
            try:
                old=lib.current()[:3]
                saved=dict(sample(),result="战败")
                Path(folder,"watch-last.json").write_text(dump(saved),encoding="utf8")
                with patch("client.spectate._get",side_effect=ConnectionRefusedError) as get:
                    a=lib.request(dict(op="watch",initial=True))
                    get.assert_called_once_with("dashboard")
                    self.assertEqual(a["notice"],"未连接本机观战后台")
                    self.assertEqual(a["archive"]["revision"],32)
                    self.assertEqual(a["archiveResult"],"战败")
                    self.assertFalse(a["board"])
                opened=lib.request(dict(op="watch-file",data=saved))
                self.assertEqual(opened["board"],a["archive"])
                bad=deepcopy(saved)
                bad["snapshot"]["matchId"]=24
                with self.assertRaises(ValueError):
                    lib.request(dict(op="watch-file",data=bad))
                self.assertEqual(lib.current()[:3],old)
            finally:
                lib.close()

    def test_poll_over_loopback_only_gets_dashboard_and_active_match(self):
        with TemporaryDirectory() as folder,patch("client.spectate.http.client.HTTPConnection") as conn:
            lib=Library(folder)
            try:
                response=conn.return_value.getresponse.return_value
                response.status=200
                payload=sample()
                dash=dict(workers=[dict(accountId="testing",currentMatchId=23)])
                newer=deepcopy(payload)
                newer["snapshot"].update(turn=8,active="right",revision=33)
                response.read.side_effect=[dump(x).encode() for x in (dash,payload,dash,newer)]
                a=lib.request(dict(op="watch"))
                b=lib.request(dict(op="watch",seat=a["selected"],previous=23))
                self.assertEqual((a["board"]["revision"],b["board"]["revision"]),(32,33))
                self.assertEqual(b["board"]["state"]["active"],"my")
                self.assertEqual([c.args for c in conn.return_value.request.call_args_list],
                    [("GET","/api/afk/dashboard"),("GET","/api/afk/accounts/testing/battle")]*2)
                self.assertTrue(all(c.args==("127.0.0.1",3939) for c in conn.call_args_list))
            finally:
                lib.close()
