"""Local acceptance of task history and target selection, with fictional accounts and stubbed game I/O."""
from datetime import date, timedelta
from secrets import token_hex
import os
import time
from unittest.mock import AsyncMock, Mock, patch


def check(call,preview):
    from kards_tools import models, routes, coordination, console
    folder=console.get_data_dir()
    scripts=folder/"test-scripts"
    scripts.mkdir(exist_ok=True)
    (scripts/"local.py").write_text('NAME="Offline check"\nasync def run(ctx):\n    return ctx.alias\n',encoding="utf8")
    now=routes._now_iso()
    vault=models.VaultData(accounts=[models.StoredAccount(id=k,alias=k,device_id="local-"+k,
        device_password="synthetic",updated_at=now,created_at=now,
        profile=models.AccountProfile(player_id=10+i,user_id=20+i,refreshed_at=now))
        for i,k in enumerate(("red","blue","grey"))])
    reg=models.RegistrySnapshot(exists=True,device_id="local-red",device_password="synthetic")
    def find(device):
        return next(a for a in vault.accounts if a.device_id==device)
    async def session(device,_password,_settings,worker):
        return await worker("simulated",find(device).profile)
    async def refresh(device,*_):
        return find(device).profile
    async def daily(**kwargs):
        if kwargs["alias"]=="blue":
            raise ValueError("isolated failure")
        return dict(steps=["test"],profile=find(kwargs["device_id"]).profile)
    def wait(job,status="done",accounts=("red",)):
        for _ in range(160):
            task=call("tasks/"+job["taskId"])["task"]
            if task["status"]!="running" and not coordination.occupied():
                break
            time.sleep(.025)
        assert task["status"]==status and task["percent"]==100,(job["task"]["type"],task["status"])
        assert task["completed"]==task["total"]==len(accounts)
        assert sorted(x["alias"] for x in task["items"])==sorted(accounts)
        assert task==next(t for t in call("tasks")["tasks"] if t["id"]==task["id"])
        assert "_deviceId" not in str(task) and "_profile" not in str(task)
        return task
    data={"skippedFactions":["japan"],"alreadyCompletedFactions":[],"failedFactions":[]}
    empty=AsyncMock(return_value=[])
    ack=AsyncMock(return_value={"test":True})
    with patch.dict(os.environ,KARDS_TOOLS_SCRIPTS_DIR=str(scripts)),patch.multiple(routes,
            load_vault=lambda:vault,save_vault=Mock(),read_kards_registry=lambda:reg,write_kards_registry=Mock(),
            launch_kards_game=Mock(return_value=9999),stop_kards_processes=Mock(return_value=1),
            detect_kards_exe_candidates=lambda:["local-test"],update_saved_profile=Mock(),
            run_with_session=session,refresh_profile_resources=refresh,_run_daily_routine_for_account=daily,
            fetch_server_config=AsyncMock(return_value={"fixture":True}),fetch_player_stats=empty,
            fetch_daily_missions=empty,fetch_decks=AsyncMock(return_value=[{"name":"test-deck"}]),
            fetch_packs=AsyncMock(return_value=[{"id":7}]),fetch_store_offers=AsyncMock(return_value={}),
            extract_free_offers=lambda _:[],complete_all_tutorials=AsyncMock(return_value=data),
            claim_crate=ack,claim_national_reward=ack,finish_daily_mission=ack,claim_new_player_login_reward=ack,
            open_pack=AsyncMock(return_value={"total_dust":2}),redeem_code=AsyncMock(return_value={"status":"redeemCodeClaimed"})),\
            patch.multiple(console,load_vault=lambda:vault,run_with_session=session,update_saved_profile=Mock(),
                           set_player_name=AsyncMock(return_value={"player_name":"sample"})):
        assert call("server-config")["config"]["fixture"]
        overview=call("current/overview?refresh=true")
        assert overview["matchedAccountId"]=="red" and overview["decks"][0]["name"]=="test-deck"
        assert overview["profile"]["unopenedPacksCount"]==1
        assert call("current/claim-crate",{})["test"]
        assert call("current/claim-nation-reward",dict(faction="japan",level=1))["test"]
        assert call("current/missions/finish",dict(missionId=2,counter=5))["test"]
        assert call("current/store/claim-free",{})["claimed"]==0
        assert call("current/packs/open",dict(packId=7))["total_dust"]==2
        assert call("current/packs/open-all",{})["openedCount"]==1
        assert call("current/redeem",dict(code="LOCAL-TEST"))["status"]=="redeemCodeClaimed"
        assert call("current/tutorials/skip-all",{})["ok"]
        vault.accounts[0].profile.new_player_login_reward=models.NewPlayerLoginReward(claimable=True)
        assert call("current/login-reward/claim",{})["test"]
        assert not vault.accounts[0].profile.new_player_login_reward.claimable
        assert call("accounts/red/refresh",{})["account"]["id"]=="red"
        wait(call("accounts/refresh-all",dict(accountIds=["red","red"])))
        one=dict(accountIds=["red"])
        assert coordination.reserve("blue","挂机")
        try:
            job=call("scripts/builtin/daily-routine",dict(accountIds=["red","blue","red"]))
            for _ in range(80):
                partial=call("tasks/"+job["taskId"])["task"]
                if partial["completed"]==1:
                    break
                time.sleep(.025)
            assert partial["status"]=="running" and partial["percent"]==50 and partial["items"][0]["alias"]=="red"
            call("tasks",method="DELETE")
            assert [t["id"] for t in call("tasks")["tasks"]]==[job["taskId"]]
        finally:
            coordination.release("blue")
        partial=wait(job,"partial",("red","blue"))
        assert partial["succeeded"]==partial["failed"]==1 and partial["items"][1]["error"]=="isolated failure"
        wait(call("scripts/builtin/claim-free-store",one))
        wait(call("scripts/builtin/skip-tutorials",one))
        wait(call("scripts/builtin/redeem-batch",dict(**one,codes=["LOCAL-BATCH"])))
        assert call("scripts/custom")["scripts"][0]["fileName"]=="local.py"
        custom=wait(call("scripts/custom/run",dict(**one,scriptName="local.py",target="selected")))
        assert custom["items"][0]["result"]=="red"
        assert set(call("console/claims/red"))=={"LOCAL-BATCH","LOCAL-TEST"}
        assert not call("console/claims/blue")
        expiry=(date.today()+timedelta(days=3)).isoformat()
        code=dict(codes=["LOCAL-TEST"],expiry=expiry,auto=True,edit=True,accountIds=["red","blue","blue"])
        assert call("console/codes",code)["queued"]==1
        assert not call("console/codes",code)["queued"]
        checked=next(c for c in call("console")["codes"] if c["code"]=="LOCAL-TEST")
        assert checked["expiry"]==expiry and checked["auto"] and checked["pending"]==checked["total"]==1
        call("console/group",dict(name="dynamic",accountIds=["red","blue"]))
        call("console/plans",dict(scope="groups",groups=["dynamic"],hours=2,immediate=True))
        call("console/group",dict(name="",accountIds=["red"]))
        with console.database() as db:
            console.schedule_due(db,vault,int(time.time())+1)
        assert call("console")["waiting"]=={"blue":2}
        assert call("console/rename/red",{"name":"sample"})["name"]=="sample"
        assert call("accounts/grey",dict(alias="local edit",tags=["group"]),"PATCH")["account"]["alias"]=="local edit"
        assert call("accounts/grey",method="DELETE")["deleted"]
        assert [a["id"] for a in call("accounts")["accounts"]]==["red","blue"]
        settings=call("settings",{"afkMatchIntervalSeconds":7,"language":"zh-Hans"},"PATCH")["settings"]
        assert settings["afkMatchIntervalSeconds"]==7 and not settings["apiKey"]
        assert call("process/detect-exe")["candidates"]==["local-test"]
        assert call("process/launch",{})["pid"]==9999
        assert call("process/stop",{})["stopped"]==1
        assert call("accounts/blue/switch",dict(restartGame=False))["switched"]
        routes.write_kards_registry.assert_called_once()
        assert routes.launch_kards_game.call_count==routes.stop_kards_processes.call_count==1
        backup=call("backups/now",dict(reason="temporary"))["backup"]
        assert any(b["id"]==backup["id"] for b in call("backups")["backups"])
        assert call("backups/"+backup["id"]+"/restore",{})["restored"]
        assert routes.write_kards_registry.call_count==2
        assert call("backups/"+backup["id"],method="DELETE")["deleted"]
        with patch.multiple(routes,generate_device_credentials=lambda:("generated-local","fake"),
                  start_batch_create_job=Mock(return_value={"accepted":"fixture"}),
                  login_with_device=AsyncMock(return_value=("unused",vault.accounts[0].profile)),
                  link_email_account=AsyncMock(return_value="stubbed")):
            assert call("accounts/import-current",{"verify":False})["updated"]
            synthetic=call("accounts",dict(alias="added",deviceId="test-only",devicePassword="fake",verify=False))
            assert synthetic["account"]["alias"]=="added"
            assert call("accounts/generate",dict(alias="local",createOnServer=False))["account"]["alias"]=="local"
            routes.login_with_device.assert_not_called()
            assert call("accounts/batch-create",dict(count=1))["accepted"]=="fixture"
            routes.start_batch_create_job.assert_called_once()
            assert call("accounts/red/link-email",dict(action="create_new_link",email="demo@example.invalid",
                      password="fake"))["resultText"]=="stubbed"
            routes.link_email_account.assert_awaited_once()
        # The source and destination are both in-memory fixtures. Exercise the real portable format.
        phrase=token_hex(16)
        package=call("vault/export",dict(passphrase=phrase))
        assert package["accountCount"]==4 and "local-red" not in package["bundle"]
        vault.accounts.pop(0)
        vault.accounts.append(vault.accounts[0].model_copy(update={"id":"extra","device_id":"extra","alias":"extra"}))
        fields=dict(passphrase=phrase,bundle=package["bundle"],merge=False)
        before=vault.model_dump()
        cancel=preview(fields)
        assert (cancel["updated"],cancel["added"],cancel["removed"])==(3,1,1)
        assert cancel["leaving"]==["extra"] and cancel["hasSettings"]
        assert "local-red" not in str(cancel) and phrase not in str(cancel)
        preview(dict(fields,passphrase="deliberately incorrect"),400)
        assert vault.model_dump()==before
        fields["merge"]=True
        call("vault/import",dict(**fields,jjTicket=cancel["ticket"]),expected=400)
        stale=preview(fields)
        vault.accounts[0].alias="updated since preview"
        call("vault/import",dict(**fields,jjTicket=stale["ticket"]),expected=400)
        assert len(vault.accounts)==4
        report=preview(fields)
        assert report["removed"]==0
        assert call("vault/import",dict(**fields,jjTicket=report["ticket"]))==dict(added=1,updated=3,total=5)
        call("vault/import",dict(**fields,jjTicket=report["ticket"]),expected=400)
        assert len(vault.accounts)==5
        print("OK: synthetic task queue, partial failure, account scopes, dynamic groups, expiry, settings and simulated machine")
