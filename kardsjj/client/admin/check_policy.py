"""Exercise native routes and real queue workers with synthetic profiles and no remote transport."""
import asyncio
from itertools import count
from threading import Event
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from ..control import hub, handle


def check(call,read_decks):
    from kards_tools import afk_manager as m, routes, models, coordination, kards_api
    from ..control.sample_decks import samples
    decks=samples("japan")
    room="TestRoom9"
    async def session(device,password,settings,callback):
        assert device.startswith("test-")
        return await callback("local",profile)
    keys=list("abcdefg")
    profile=models.AccountProfile(user_id=110,player_id=111,refreshed_at=m._now_iso())
    vault=models.VaultData(accounts=[models.StoredAccount(id=k,alias="local-"+k,device_id="test-"+k,
        device_password="",created_at=m._now_iso(),updated_at=m._now_iso(),profile=profile) for k in keys])
    vault.settings.afk_match_interval_seconds=1
    numbers=count(8000)
    now=[0]
    keep=MagicMock()
    keep.return_value.__aenter__.return_value=keep.return_value
    net=MagicMock()
    net.__aenter__.return_value=net
    net.put=AsyncMock()
    net.delete=AsyncMock()
    net.post=AsyncMock(return_value=SimpleNamespace(status_code=200,is_success=True))
    net.get=AsyncMock(side_effect=lambda url,**kw:
        SimpleNamespace(status_code=204,text="") if url.endswith("/reconnect") else
        SimpleNamespace(status_code=200,json=lambda:{"winner":True}))
    ready=Event()
    proceed=Event()
    async def play(client,bridge,**kw):
        assert client is net
        key=next(k for k in keys if hub.lookup(handle(k),bridge.pilot.match) is bridge.pilot)
        pilot=bridge.pilot
        def toggle(value):
            hub.command(dict(seat=handle(key),match=pilot.match,ownership=pilot.ownership,command=value))
        if key=="a" and m.sessions.view()[key]["completed"]==0:
            from ..test_spectate import sample
            packet=sample()["snapshot"]
            for i in (1,2,9):
                kw["report"]("battle_view",board=packet,action_id=i,actor="right",
                             kind="XActionEndOfTurn",source=None,target=None,code=None)
            ready.set()
            assert await asyncio.to_thread(proceed.wait,6)
        toggle("manual")
        if key=="c":
            now[0]+=61
            assert m.deadline_reached(key) and not kw["stop"].is_set()
        if key=="d" and m.sessions.view()[key]["completed"]==0:
            toggle("ai")
        return True

    def dashboard():
        return call("afk/dashboard")
    def start(key,mode=None,after="pause",limit=0):
        previous=dashboard()["jj"].get(key,{})
        plan=dict(revisions={key:previous.get("revision","")})
        if mode:
            plan.update(mode=mode,after={key:after},limit=limit,queue="code" if key=="d" else "ranked",
                        picks={key:[read_decks(key,"japan")[1 if key=="d" else 2]["key"]]})
            if key=="d":
                plan["battleCode"]=room
        else:
            plan["resume"]=True
        return call("afk/accounts/"+key+"/start",dict(faction="japan",jj=plan))["worker"]
    def wait():
        for _ in range(200):
            if not m._active_count and not m._pending:
                assert not coordination.occupied()
                return dashboard()["jj"]
            time.sleep(.05)
        raise AssertionError("worker not released")
    with patch.multiple(m,MAX_ACTIVE=2,BASE_URL="test://isolated",KardsWsKeepalive=keep,
            EngineBridge=MagicMock(),load_vault=lambda:vault,
            get_or_login_session=AsyncMock(return_value=("local",profile)),
            fetch_decks=AsyncMock(return_value=decks),_build_headers=lambda *a,**kw:{},
            _apply_post_progress_to_profile=lambda *a:None,
            wait_for_opening=AsyncMock(side_effect=lambda *a,**kw:(next(numbers),{})),
            play_match=play),patch.object(m.httpx,"AsyncClient",return_value=net),\
            patch.object(kards_api,"run_with_session",session),patch.object(m.sessions,"clock",lambda:now[0]),patch.multiple(routes,load_vault=lambda:vault,
            get_saved_session=lambda _:("local",profile),
            refresh_profile_resources=AsyncMock(return_value=profile.model_copy(update={"gold":12})),
            save_vault=MagicMock()):
        try:
            a=read_decks("a","japan")
            b=read_decks("b","japan")
            assert len(a)==3 and a[0]["key"]!=b[0]["key"] and a[1]["reserve"]
            assert read_decks("a","germany")==[]
            batch=call("afk/batch-start",dict(accountIds=["a","b","a","missing"],faction="japan",
                    jj=dict(mode="games",limit=2,after={"b":"continue"},revisions={"a":"","b":"","missing":""},
                            queue="casual",picks={"a":[a[0]["key"]],"b":[b[1]["key"]]})))
            assert batch["count"]==2 and [e["accountId"] for e in batch["errors"]]==["missing"]
            assert ready.wait(4)
            seat=call("afk/accounts/a/battle")
            assert seat["snapshot"]["revision"]==9 and seat["matchId"]==seat["snapshot"]["matchId"]
            proceed.set()
            rows=wait()
            assert (rows["a"]["status"],rows["a"]["completed"])==("paused",1)
            assert (rows["b"]["status"],rows["b"]["completed"])==("complete",2)
            start("a")
            assert wait()["a"]["completed"]==2
            start("c","minutes","continue",1)
            start("d","continuous","end")
            rows=wait()
            assert rows["c"]["status"]=="complete" and rows["c"]["completed"]==1
            assert rows["d"]["status"]=="ended" and rows["d"]["completed"]==2
            start("e","single")
            assert wait()["e"]["status"]=="complete"
            matches=dashboard()["matches"]
            assert len(matches)==net.post.await_count==8 and all(x["ok"] for x in matches)
            from collections import Counter
            sent=Counter((c.kwargs["json"]["deck_id"],c.kwargs["json"]["extra_data"]) for c in net.post.await_args_list)
            assert sent=={(1,"unranked validate_turn_switches:1 "):2,(2,"classic validate_turn_switches:1 "):2,
                          (2,"battle_code:"+room+" validate_turn_switches:1 "):2,(3," validate_turn_switches:1 "):2}
            assert room not in str(dashboard()) and room not in m.sessions.path.read_text("utf8")
            assert {x["jjQueue"] for x in matches}=={"classic","code","ranked","casual"}
            assert len({x["matchId"] for x in matches})==8
            from ..control.history import read_replay
            item=next(x for x in matches if x.get("jjReplay"))
            replay=read_replay(m.get_data_dir(),matches,item["jjReplay"]["key"])
            assert [f["revision"] for f in replay["frames"]]==[1,2,9] and replay["gaps"]
            assert replay["manual"] and "secret_" not in str(replay)
            for match in matches:
                log=call("afk/logs/"+match["logFile"]+"?tail=40")
                assert room not in str(log)
                last=log["entries"][-1]
                assert last["phase"]=="recorded" and last["matchId"]==match["matchId"]
                assert last["controller"]==("manual" if match["jjManual"] else "ai")
                assert all(x["accountId"]==match["accountId"] for x in log["entries"])
            with patch.object(m,"MAX_ACTIVE",0):
                start("f","minutes","end",1)
                start("g","continuous")
                now[0]+=600
                assert dashboard()["jj"]["f"]["seconds"]==60
                assert call("afk/accounts/f/stop",{})["worker"]["status"]=="stopped"
                assert dashboard()["jj"]["g"]["status"]=="queued"
                assert call("afk/batch-stop",{"accountIds":["g","g"]})["workers"][0]["status"]=="stopped"
                start("f","single")
                start("g","continuous")
                assert call("afk/stop-all",{})["stopped"]==2
                assert wait()["g"]["status"]=="ended" and net.post.await_count==8
            # Rejected private room and changed deck cannot fall back to any public queue.
            with patch.object(net,"post",AsyncMock(return_value=SimpleNamespace(status_code=400,is_success=False))) as refused:
                start("d","continuous")
                assert wait()["d"]["status"]=="error"
                assert refused.await_count==1 and refused.await_args.kwargs["json"]["extra_data"].startswith("battle_code:"+room+" ")
                assert room not in str(dashboard())
            stale=dashboard()["jj"]["e"]
            with patch.object(m,"fetch_decks",AsyncMock(return_value=decks[:2])):
                call("afk/accounts/e/start",dict(faction="japan",jj=dict(mode="single",queue="ranked",
                    picks={"e":stale["picks"]},revisions={"e":stale["revision"]})))
                assert wait()["e"]["status"]=="error" and net.post.await_count==8
                assert "已选卡组均失效" in str(dashboard()["matches"])
            refreshed=call("afk/accounts/f/refresh-resources",{})["account"]
            assert refreshed["id"]=="f" and refreshed["profile"]["gold"]==12
            assert call("afk/matches",method="DELETE")["cleared"]
            assert not dashboard()["matches"]
            print("OK: AFK 47-56, four modes, 8 settlements, parallel handover, resume, queue stops, logs, mock refresh")
        finally:
            proceed.set()
            m.stop_all_afk()
            wait()
