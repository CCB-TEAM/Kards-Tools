"""Exercise the pinned router with synthetic, offline-only accounts. Run in the v2 venv."""
import asyncio
from contextlib import ExitStack
from pathlib import Path
import socket
import sys
import httpx
from tempfile import TemporaryDirectory
from unittest.mock import patch, AsyncMock, Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from client.tools_worker import router_app,execute
from client.tools_console import IdentityChanged
from client.library import Library

CODE="%%35|;;bO;5B5P5v5yEtFNjNtQzm"


class OfflineRoutes:
    def __init__(self):
        self.stack=ExitStack()
        original=socket.socket.connect
        def loopback(sock,address):
            if address[0] not in ("127.0.0.1","::1"):
                raise AssertionError("No outbound sockets")
            return original(sock,address)
        self.stack.enter_context(patch.object(socket.socket,"connect",loopback))
        self.reads=[]
        self.owner=31
        self.stack.enter_context(patch("httpx.AsyncHTTPTransport.handle_async_request",side_effect=self.inventory))
        self.app,self.routes=router_app()
        from kards_tools import models as m, kards_api
        self.m=m
        r=self.routes
        self.real_filter=r.extract_free_offers
        self.records=[]
        p=m.AccountProfile(user_id=21,player_id=31,player_name="杉林 · 隔离测试",gold=120,diamonds=8,
            email="private@example.invalid",claimable_crate_level=3,refreshed_at="test",stars=7,dust=45,
            nations=m.NationLevels(germany=1),new_player_login_reward=m.NewPlayerLoginReward(claimable=True,day=2))
        v=m.VaultData(accounts=[m.StoredAccount(id=str(i),alias="测试档案 "+str(i),device_id="demo-"+str(i),
            device_password="fake",created_at="test",updated_at="test",profile=p.model_copy(update={"player_id":30+i,
            "player_name":"杉林 · 隔离测试" if i==1 else "测试角色 "+str(i)})) for i in (1,2,3)])
        self.current="demo-1"
        r.read_kards_registry=lambda:m.RegistrySnapshot(exists=True,device_id=self.current,device_password="fake")
        r.get_kards_process_status=lambda:m.ProcessStatus(running=False)
        r.load_vault=lambda:v
        r.save_vault=Mock()
        r.update_saved_profile=Mock()
        async def dummy_session(visible,unused,settings,action):
            return await action("fake",next(a.profile for a in v.accounts if a.device_id==visible))
        async def resources(device,unused,profile,settings):
            self.records.append(device)
            return profile
        r.run_with_session=dummy_session
        r.refresh_profile_resources=resources
        r.fetch_packs=AsyncMock(return_value=[{}])
        r.fetch_daily_missions=AsyncMock(return_value=[dict(counter=2),dict(counter=6,canceled=True)])
        r.finish_daily_mission=AsyncMock(side_effect=AssertionError("mission mutation"))
        r.fetch_decks=AsyncMock(return_value=[dict(name="日美 · 一号",id=91,deck_code=CODE),
            dict(name="日美 · 二号",id=92,deck_code=CODE),dict(name="待补全",id=93,deck_code="broken")])
        r.fetch_player_stats=AsyncMock(return_value=[])
        r.fetch_store_offers=AsyncMock(return_value={"groups":[{"offers":[
            {"offerId":5,"items":[{}],"gold":0,"title":"每日免费补给"},
            {"offerId":6,"items":[{}],"gold":100,"title":"有价商品"},
            {"offerId":7,"items":[{}],"gold":0,"diamonds":9,"title":"混合价格"},
            {"offerId":8,"items":[{}],"title":"未知价格"}]}]})
        r.claim_crate=AsyncMock(return_value={"items":[]})
        r.claim_national_reward=AsyncMock(return_value={"items":[]})
        r.claim_new_player_login_reward=AsyncMock(return_value={"day":2})
        self.tx=kards_api.purchase_store_offer=AsyncMock(return_value={"items":[]})
        self.reject=kards_api.KardsApiError("rejected",400)

    async def inventory(self,request):
        from kards_tools import kards_api
        assert request.method=="GET"
        self.reads.append(request.url.path)
        if str(request.url)==kards_api.BASE_URL+"/players/31/library":
            return httpx.Response(200,json={"cards":[dict(player_id=self.owner,card_type="5P",count=1,gold_card_count=1)]})
        if str(request.url)==kards_api.BASE_URL+"/items/31":
            return httpx.Response(200,json={
                "items":[dict(item_id="emote_hello",cnt=0),dict(item_id="avatar_test",cnt=1)],
                "equipped_items":[dict(faction="Japan",slot="emote_1",item_id="emote_hello")]})
        raise AssertionError("offline")

    def __call__(self,source,path,body=None,*,refresh=False,current=None,scope=None):
        assert source=="local"
        msg=dict(method="GET" if body is None else "POST",path=path,body=body,current=current,scope=scope,
                 query={"refresh":"true"} if refresh else {})
        try:
            result=asyncio.run(execute(self.app,self.routes,msg))
            if path=="/current/inventory" and result["status"]==409:
                raise IdentityChanged("isolated inventory mismatch")
            if result["status"]!=200:
                raise ValueError("isolated response "+str(result["status"]))
            return result["data"]
        finally:
            self.routes.extract_free_offers=self.real_filter


def test():
    api=OfflineRoutes()
    with TemporaryDirectory() as path:
        lib=Library(path)
        lib.tools.transport=api
        try:
            start=lib.request({"op":"tools-connect","source":"local"})
            assert len(start["accounts"])==3 and "private@" not in str(start)
            token=start["token"]
            read=lib.request({"op":"tools-login","token":token})
            token=read["token"]
            assert sorted(api.reads)==["/items/31","/players/31/library"]
            assert read["inventory"]["types"]==1 and read["inventory"]["equipped"]==1
            assert read["decks"][0]["missing"]==37
            state=lib.request({"op":"collection-read","scope":read["scope"]})
            assert state["owned"]["data"]=={"5P":[1,1]} and state["emotes"]["data"]["3"][0]=="哈喽"
            assert [o["key"] for o in read["rewards"]]==["crate","login","nation-Germany","free-5"]
            assert "private@" not in str(read) and read["missions"]==[2]
            keys=[d["key"] for d in read["decks"] if not d["issue"]]
            lib.request({"op":"tools-import","keys":keys,"token":token})
            assert len(lib.request({"op":"collection-read","scope":read["scope"]})["decks"])==2
            assert not lib.request({"op":"collection-read"})["decks"]
            api.records.clear()
            r=lib.request({"op":"tools-refresh","token":token,"keys":["1","3"]})
            assert api.records==["demo-1","demo-3"] and len(r["results"])==2
            r=lib.request({"op":"tools-claim","token":token,"keys":["login","crate","nation-Germany","free-5"],"confirm":True})
            assert all(o["state"]=="后台已受理" for o in r["results"]),r
            assert api.tx.await_count==1 and api.tx.await_args.args[4]==4
            read=lib.request({"op":"tools-login","token":token})
            api.tx.reset_mock()
            api.tx.side_effect=api.reject
            fail=lib.request({"op":"tools-claim","token":read["token"],"keys":["free-5","crate"],"confirm":True})
            assert api.tx.await_count==1 and api.tx.await_args.args[4]==4
            assert fail["results"][1]["state"]=="未执行"
            api.owner=32
            try:
                lib.request({"op":"tools-login","token":read["token"]})
            except ValueError:
                assert not lib.tools.token
            else:
                raise AssertionError("accepted another player's inventory")
            api.routes.finish_daily_mission.assert_not_awaited()
            print("Kards-Tools 2.0 isolated route contract OK")
        finally:
            lib.close()
            api.stack.close()

if __name__=="__main__":
    test()
