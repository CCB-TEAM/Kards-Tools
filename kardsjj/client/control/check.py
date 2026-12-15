"""Paired worker acceptance against two synthetic engine mirrors. No network game transport."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event,Thread
from types import SimpleNamespace
from unittest.mock import AsyncMock,MagicMock,patch

from ..__main__ import serve
from . import handle,hub
from .build import ENGINE
from .host import load_manager,Pair
from .history import PublicReplay,read_replay


async def manager_boundaries(folder):
    """Use the real worker loop with entirely local account and transport doubles."""
    os.environ["KARDS_TOOLS_DATA_DIR"]=str(Path(folder)/"test-only")
    manager=load_manager()
    account=SimpleNamespace(id="test-manager",alias="test",device_id="test",device_password="")
    from .matching import options
    from .sample_decks import samples
    decks=samples("germany")
    pick=options(account.id,101,"germany",decks)[0]["key"]
    manager.sessions.queue(account.id,"test","germany",dict(mode="single",revisions={account.id:""},
                          queue="ranked",picks={account.id:[pick]}))
    manager.sessions.grant(account.id)
    settings=SimpleNamespace(afk_match_interval_seconds=1)
    keepalive=MagicMock()
    keepalive.return_value.__aenter__.return_value=keepalive.return_value
    net=MagicMock()
    net.__aenter__.return_value=net
    net.put=AsyncMock()
    net.delete=AsyncMock()
    net.post=AsyncMock(return_value=SimpleNamespace(status_code=200,is_success=True))
    busy=SimpleNamespace(status_code=200,text='{"match":{"match_id":999}}')
    idle=SimpleNamespace(status_code=204,text='')
    result=SimpleNamespace(status_code=200,json=lambda:{"winner":True})
    net.get=AsyncMock(side_effect=[busy,idle,result])
    async def play(client,bridge,**kw):
        assert client is net
        assert hub.lookup(handle(account.id),1000) is bridge.pilot
        return True
    async def start():
        await manager._afk_loop_for_account(account=account,settings=settings,faction="germany",stop_event=Event())
    with patch.multiple(manager,BASE_URL="test://isolated",KardsWsKeepalive=keepalive,
            load_vault=lambda:SimpleNamespace(settings=settings),
            get_or_login_session=AsyncMock(return_value=("test",SimpleNamespace(player_id=101))),
            fetch_decks=AsyncMock(return_value=decks),_build_headers=lambda *a,**kw:{},
            _build_nation_progress=lambda *a:None,
            _apply_post_progress_to_profile=lambda *a:None,wait_for_opening=AsyncMock(return_value=(1000,deal())),
            play_match=play,_record_match=MagicMock()),patch.object(manager.httpx,"AsyncClient",return_value=net):
        try:
            await start()
        except manager.MatchError as exc:
            assert "已有对局" in str(exc)
        else:
            raise AssertionError("existing match not protected")
        net.post.assert_not_awaited()
        net.delete.assert_not_awaited()
        assert all(call.args[0].endswith("/heartbeat") for call in net.put.await_args_list)
        await start()
        net.post.assert_awaited_once()
        manager._record_match.assert_called_once()
        assert hub.lookup(handle(account.id),1000) is None
        print("existing match preserved, one new session, no requeue")


def deal(start="left"):
    def card(i,name,zone,n):
        return dict(card_id=i,name=name,is_gold=False,location=zone,location_number=n)
    starting=dict(is_ai_match=False)
    for side,i in [('left',1),('right',41)]:
        names=['card_unit_111th_indian_brigade']*2+['card_unit_panzer_38_t','card_unit_neutral_force']
        starting['location_card_'+side]=dict(card(i,'card_location_berlin','board_hq'+side,0),faction='Germany')
        starting['ally_faction_'+side]='Britain'
        starting['starting_hand_'+side]=[card(i+j+1,name,'hand_'+side,j) for j,name in enumerate(names)]
        starting['deck_'+side]=[card(i+j+5,'card_unit_panzer_38_t','deck_'+side,j) for j in range(10)]
    return dict(starting_data=starting,match=dict(match_id=1000,player_id_left=101,player_id_right=102,
                start_side=start,match_type='battle'))


class Isolated:
    def __init__(self,other,data):
        self.other=other
        self.data=data
        self.sent=[]
        self.packets=[]
        self.done=False
        self.last=None

    def response(self,payload):
        import httpx
        return httpx.Response(200,json=payload)

    def mulligan(self,side):
        return self.response(dict(deck=self.data['starting_data']['deck_'+side],replacement_cards=[]))

    async def get(self,url,**kw):
        return self.mulligan(url.rsplit("/",1)[1]) if "/mulligan/" in url else self.response("running")

    async def put(self,url,**kw):
        if not url.endswith("actions"):
            return self.response({})
        if self.done:
            return self.response({"match":{"status":"finished"}})
        cursor=kw["json"]["min_action_id"]
        return self.response({"match":{"status":"running"},"actions":self.packets[cursor-1:]})

    async def accept(self,plan):
        self.packets.append(plan["packet"])
        await self.other.call("apply",action=plan["action"])

    async def post(self,url,**kw):
        if url.endswith("mulligan"):
            return self.mulligan(self.data["match"]["start_side"])
        assert url.endswith("actions") and kw["json"]["a"] and self.last
        action=self.last["action"]
        assert action["action_id"]==len(self.packets)+1
        self.sent.append(action["action_type"])
        await self.accept(self.last)
        if self.sent[-1]=="XActionEndOfTurn":
            await self.accept(await self.other.call("plan",action_id=len(self.packets)+1))
            menu=await self.other.call("options")
            end=next(p for p in menu["plays"] if p["cmd"]["kind"]=="end_turn")
            await self.accept(await self.other.call("plan",action_id=len(self.packets)+1,pick=end))
        return self.response({})


@asynccontextmanager
async def isolated(folder,port=0,side="left",opening_type="battle",example=False):
    os.environ["KARDS_TOOLS_DATA_DIR"]=str(Path(folder)/"test-only")
    manager=load_manager()
    from kards_tools import afk_match as worker
    account="test-only"
    data=deal(side)
    if example:
        from ..offline import deck
        for label,i,name in (("left",1,"德国"),("right",41,"英国")):
            data["starting_data"]["deck_"+label]=[
                dict(card_id=i+5+j,name=k,is_gold=False,location="deck_"+label,location_number=j)
                for j,k in enumerate(deck(name)[:33])]
    player=data["match"]["player_id_"+side]
    match,start,_,opponent,order=worker.parse_opening(data,player)
    manager._workers[account]=dict(accountId=account,status="running",currentMatchId=1000)
    replay=PublicReplay()
    def report(phase,**args):
        if phase=="battle_view":
            manager._publish_board(account,1000,**args)
            replay.observe(manager.get_battle_view(account))
    async with worker.EngineBridge(ENGINE) as own, worker.EngineBridge(ENGINE) as other:
        await other.call("init",match_data=match,starting_data=start,creation_order=order,player_id=opponent)
        # The second engine is a local reference. Exercise the actual worker's opening adapter.
        data["match"]["match_type"]=opening_type
        fake=Isolated(other,data)
        fake.replay=replay
        call=own.call
        async def trace(op,**args):
            result=await call(op,**args)
            if op=="plan":
                fake.last=result
            return result
        own.call=trace
        with hub.attach(account,1000,own),serve(folder,port) as server:
            server.library.paired=Pair(manager)
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            task=asyncio.create_task(worker.play_match(fake,own,base_url="test://isolated",headers={},
                    snapshot=data,player_id=player,stop=Event(),report=report))
            try:
                yield server,fake,task
            finally:
                fake.done=True
                server.shutdown()
                thread.join()
                server.library.close()
                try:
                    await asyncio.wait_for(task,6)
                finally:
                    manager._workers.pop(account,None)
                    manager._boards.pop(account,None)


async def check(browser=False,side="left"):
    with TemporaryDirectory() as folder:
        if not browser:
            await manager_boundaries(folder)
        opening_type="unranked" if side=="left" else "classic"
        async with isolated(folder,18537 if browser else 0,side,opening_type) as (server,fake,task):
            if browser:
                pilot=hub.lookup(handle("test-only"),1000)
                delay=pilot.delay
                async def first_decision(ticket,seconds):
                    if len(fake.sent)==1 and pilot.mode=="ai":
                        while pilot.ticket==ticket and not fake.done:
                            await asyncio.sleep(.05)
                        return
                    await delay(ticket,seconds)
                pilot.delay=first_decision
            def watch():
                return server.library.request(dict(op="watch"))
            def act(v,command,index=None):
                c=v['control']
                return server.library.request(dict(op="watch-control",match=v['match'],seat=v['selected'],
                    ownership=c['ownership'],ticket=c['ticket'],revision=v['board']['revision'],command=command,index=index))
            async def wait(until):
                for _ in range(260):
                    if task.done():
                        await task
                        raise AssertionError("对局提前结束")
                    v=watch()
                    if v.get('control') and until(v):
                        return v
                    await asyncio.sleep(.05)
                raise AssertionError((fake.sent, v.get('control')))
            v=await wait(lambda v:v['board']['revision']==1)
            opening=v["board"]["state"]
            assert sum(opening["knownDeck"].values())==opening["counts"]["my"]["deck"]
            if browser:
                print("Isolated test http://"+server.host+"/#watch",flush=True)
                # Hold the isolated first decision during browser setup, still allow interruption.
                for _ in range(600):
                    if task.done() or len(fake.sent)>=9:
                        break
                    await asyncio.sleep(.5)
                print("submitted",fake.sent,flush=True)
                return
            act(v,"manual")
            for expected in ("deploy","end","move","end","attack"):
                v=await wait(lambda v:v['control']['options'])
                opts=v['control']['options']
                i=next(i for i,o in enumerate(opts) if o["type"]==expected)
                if expected=="attack":
                    assert opts[i]["target"]=="hq"
                print(v['board']['revision'],opts[i]["label"],flush=True)
                act(v,"play",i)
                try:
                    act(v,"play",i)
                except ValueError:
                    pass
                else:
                    raise AssertionError("stale action accepted")
            v=await wait(lambda v:v['control']['options'])
            assert v["board"]["state"]["enemy"]["hq"]==19
            assert fake.sent==['XActionStartOfTurn','PC','XActionEndOfTurn','XActionStartOfTurn','ML',
                              'XActionEndOfTurn','XActionStartOfTurn','AC'],fake.sent
            # 111th Indian Brigade has Fury. Its second attack must have its own acknowledgement.
            assert any(o["type"]=="attack" for o in v["control"]["options"])
            revision=v["board"]["revision"]
            act(v,"ai")
            v=await wait(lambda v:v["board"]["revision"]>revision and v['control']['mode']=='ai')
            assert v["board"]["state"]["enemy"]["hq"]==18
            act(v,"manual")
            v=await wait(lambda v:v['control']['options'])
            assert not any(o["type"]=="attack" for o in v["control"]["options"])
            assert len(fake.sent)==9 and fake.sent[-1]=="AC"
            print("manual -> AI -> manual verified",fake.sent)
            public=fake.replay.save(Path(folder),"test-only",1000)
            # The other mirror also emitted a start and an end on each of its two turns.
            assert public and public["count"]==len(fake.packets)==13 and not public["gaps"],public
            matches=[dict(accountId="test-only",matchId=1000,jjReplay=public,result="构造记录")]
            frames=read_replay(Path(folder),matches,public["key"])["frames"]
            assert [frame["revision"] for frame in frames]==list(range(1,len(fake.packets)+1))
            assert [frame["state"]["enemy"]["hq"] for frame in frames[-2:]]==[19,18]
            sizes=[sum(f["state"]["knownDeck"].values()) for f in frames]
            assert sizes[0]>sizes[-1] and sizes==[f["state"]["counts"]["my"]["deck"] for f in frames]
            for prev,frame in zip(sizes,frames[1:]):
                total=frame["state"]["counts"]["my"]["deck"]
                if prev!=total:
                    messages=frame["rows"][0]["changes"]
                    assert f"我方牌库 {prev} → {total}" in messages and any("抽入手牌" in t for t in messages),messages
            print("remaining deck",sizes)
            assert all(c["side"]=="my" or c["zone"]!="hand" for f in frames for c in f["state"]["cards"])
            print(len(frames),"public replay frames verified",side)


if __name__=="__main__":
    import sys
    asyncio.run(check("--browser" in sys.argv,"right" if "--right" in sys.argv else "left"))
