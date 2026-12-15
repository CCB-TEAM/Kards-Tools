"""Verify console HTTP, read/write on a temporary database, no game connection or real registry."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
from types import SimpleNamespace
from unittest.mock import patch

import uvicorn
from ..control import host


def check(server,port):
    def http(path,payload=None,*,key=None,origin=None,address=server.host):
        conn=HTTPConnection(address,timeout=5)
        try:
            headers={"Origin":origin or "http://"+server.host,"Content-Type":"application/json"}
            if key:
                headers["X-Tracker"]=key
            conn.request("GET" if payload is None else "POST",path,
                         None if payload is None else json.dumps(payload).encode(),headers)
            res=conn.getresponse()
            return res.status,res.read(),res.getheader("Location")
        finally:
            conn.close()

    url="/console/?source=paired"
    assert http("/",address="127.0.0.1:"+str(port))[2]=="http://"+server.host+url
    with patch.object(host.webbrowser,"open") as opened:
        host.existing(SimpleNamespace(console_port=port,admin=True,no_browser=False))
        opened.assert_called_once_with("http://"+server.host+"/console/")
    status,page,_=http(url)
    assert status==200 and b'content="paired"' in page
    key=re.search(rb'name="tracker" content="([a-f0-9]+)"',page)[1].decode()
    for asset in re.findall(rb'(?:src|href)="(/console/assets/[^"]+)"',page):
        assert http(asset.decode())[0]==200
    assert http("/record",{})[0]==403
    assert http("/record",{},key=key,origin="https://invalid.test")[0]==403
    from . import operations
    covered=set()
    def call(path,body=None,method=None,expected=200):
        req=dict(op="admin",source="paired",method=method or ("POST" if body is not None else "GET"),
                 url="/api/"+path,body=json.dumps(body) if body is not None else None)
        status,raw,_=http("/record",req,key=key)
        assert status==expected,(path,status)
        if expected!=200:
            return json.loads(raw)
        hit=[i for i,(verb,pattern) in enumerate(operations())
             if req["method"]==verb and pattern.fullmatch(req["url"].split("?")[0])]
        assert len(hit)==1,path
        covered.update(hit)
        return json.loads(raw)
    assert call("version")["version"]=="2.0.0"
    assert call("status")["accountCount"]==0
    assert call("accounts")["accounts"]==[]
    assert call("backups")["backups"]==[]
    assert call("settings")["settings"]["apiKey"]==""
    assert not call("tasks")["tasks"]
    assert not call("accounts/batch-create/status")["items"]
    assert call("afk/dashboard")["runningCount"]==0
    assert not call("console")["groups"]
    call("console/group",{"name":"离线验证","accountIds":["demo"]})
    assert call("console")["members"]=={"demo":"离线验证"}
    call("console/plans",{"scope":"groups","groups":["离线验证"],"hours":4,"immediate":False})
    plan=call("console")["plans"][0]
    assert plan["spec"]["groups"]==["离线验证"] and plan["due"]>time.time()
    for action,expected in (("pause",0),("resume",1),("delete",None)):
        call(f'console/plans/{plan["id"]}/{action}',{})
        plans=call("console")["plans"]
        assert plans[0]["enabled"]==expected if plans else expected is None
    call("console/codes",{"codes":["LOCAL-TEST"],"auto":False,"accountIds":[]})
    console=call("console")
    assert any(c["code"]=="LOCAL-TEST" for c in console["codes"]) and not console["waiting"]
    assert call("console/claims/demo")==[]
    assert call("tasks",method="DELETE")["cleared"]
    assert call("accounts/batch-create/clear",{})["cleared"]
    assert call("afk/matches",method="DELETE")["cleared"]
    print("OK: 17 local operations, native UI assets, redirect and origin checks")
    from .check_policy import check as check_policy
    def decks(account,faction):
        status,raw,_=http("/record",dict(op="admin-decks",source="paired",account=account,faction=faction),key=key)
        assert status==200
        return json.loads(raw)["decks"]
    check_policy(call,decks)
    from .check_tasks import check as check_tasks
    def preview(fields,expected=200):
        status,raw,_=http("/record",dict(op="admin-migration-preview",source="paired",**fields),key=key)
        assert status==expected,status
        return json.loads(raw)
    check_tasks(call,preview)
    print("Isolated HTTP routes:",len(covered),"/",len(operations()))
    missing=[p.pattern for i,(_,p) in enumerate(operations()) if i not in covered]
    assert not missing,missing


def main():
    with TemporaryDirectory() as folder:
        data=Path(folder)/"backend"
        os.environ["KARDS_TOOLS_DATA_DIR"]=str(data)
        host.load_manager()
        from kards_tools import routes,console
        assert console.get_data_dir().resolve()==data.resolve()
        reg=SimpleNamespace(device_id=None,device_password=None,exists=False)
        proc=SimpleNamespace(model_dump=lambda **kw:dict(running=False,processes=[]))
        serve,run=host.serve,uvicorn.Server.run
        servers=[]
        failures=[]
        def remember(*args):
            servers.append(serve(*args))
            return servers[-1]
        def inspect(instance,port):
            try:
                for _ in range(160):
                    if instance.started:
                        break
                    time.sleep(.05)
                assert instance.started
                check(servers[0],port)
            except BaseException as error:
                failures.append(error)
            finally:
                instance.should_exit=True
        def launch(instance,sockets):
            thread=Thread(target=inspect,args=(instance,sockets[0].getsockname()[1]),daemon=True)
            thread.start()
            run(instance,sockets=sockets)
            thread.join()
        argv=["admin","--admin","--data",folder+"/tracker","--console-port","0","--no-browser"]
        with patch.object(sys,"argv",argv),patch.object(uvicorn.Server,"run",launch),patch.object(host,"serve",remember),\
                patch.object(routes,"read_kards_registry",return_value=reg),patch.object(routes,"get_kards_process_status",return_value=proc):
            host.main()
        if failures:
            raise failures[0]


if __name__=="__main__":
    main()
