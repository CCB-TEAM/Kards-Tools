"""Disposable console tour. Real tracker and rule engine, no game login or remote transport."""
import argparse
import asyncio
from copy import deepcopy
from datetime import date
import json
from threading import RLock
from tempfile import TemporaryDirectory
import webbrowser

from ..control import handle,hub
from ..control.policy import Sessions
from ..control import matching
from ..control.sample_decks import samples
from ..control.history import PublicReplay
from ..control.check import isolated
from .. import collection,inventory
from ..tools_worker import player_scope


def demo_book(library):
    with library.tools.ledger(player_scope(8102),True) as db:
        collection.write_note(db,"player",dict(version=0,data={"name":"独立练习席"}))
        data=inventory.normalize(dict(cards=[["5P",1,1],["bO",1,0],["0N",1,0],["hh",3,0]],
            items=["emote_hello","emote_duty"],equipped=[["Japan","emote_1","emote_duty"]]),collection.catalog()["cards"])
        collection.sync_inventory(db,data)


def account(key,label):
    return dict(id=key,alias=label,note="本机模拟数据",tags=[],deviceIdMasked="演示",deviceIdHash=key,
                hasPassword=False,isActive=False,createdAt="2026-12-16T00:00:00Z",
                updatedAt="2026-12-16T00:00:00Z",lastSwitchedAt=None,profile=None)


class Preview:
    readonly=True

    def __init__(self,paired,board,*,many=False):
        self.accounts={"service":[account("alpha","第一观察席"),account("beta","第二观察席")],
                       "paired":[account("test-only","独立练习席"),account("sim-a","策略演练 A"),account("sim-b","策略演练 B")]}
        self.sessions=Sessions()
        self.serial=7000
        self.lock=RLock()
        self.paired=paired
        if paired is not None:
            self.replay_example(board)
        self.boards={}
        self.workers=[]
        for index,a in enumerate(self.accounts["service"]):
            mid=6101+index
            packet=deepcopy(board)
            packet["matchId"]=packet["snapshot"]["matchId"]=mid
            self.boards[a["id"]]=packet
            self.workers.append(self.worker(a,mid))
        self.accounts["service"].append(account("legacy-idle","原版空闲席"))
        self.groups={"service":["观察组"],"paired":["练习组"]}
        self.members={"service":{"alpha":"观察组"},"paired":{"test-only":"练习组"}}
        if many:
            groups=["演练一组","演练二组"]
            self.groups["paired"].extend(groups)
            for i in range(1,55):
                key=f"bench-{i}"
                self.accounts["paired"].append(account(key,f"分页演练 {i:02d}"))
                self.members["paired"][key]=groups[(i-1)%2]

    def replay_example(self,board):
        # Exercise the archive path with a clearly labelled constructed excerpt.
        example=PublicReplay()
        packet=deepcopy(board)
        packet["matchId"]=packet["snapshot"]["matchId"]=6201
        s=packet["snapshot"]
        side=s["viewer"]
        p=next(p for p in s["players"] if p["side"]==side)
        template=next(c for c in s["cards"] if c["zone"]=="hand" and c["key"]=="card_unit_panzer_38_t")
        base=deepcopy(s["ownDeck"])
        hand,deck=p["hand"],p["deck"]
        for i,(src,dest) in enumerate([(None,"hand"),("hand","deck"),("deck","hand"),("hand","support")]):
            move={"side":side,"from":src,"to":dest,"key":template["key"],"created":i==0,"derived":1}
            event=dict(id=i+1,turn=3,actor=side,kind="PC" if i==3 else "change",drawChanges=[move])
            if i==3:
                event["source"]=99
            s.update(revision=i+1,active=side,turn=3,events=[event],ownDeck=deepcopy(base))
            s["cards"]=[c for c in s["cards"] if c["id"]!=99]
            if dest=="deck":
                pool=s["ownDeck"]["counts"]
                pool[template["key"]]=pool.get(template["key"],0)+1
                s["ownDeck"]["extras"]=[dict(key=template["key"],derived=1)]
            else:
                s["cards"].append(dict(template,id=99,zone=dest,position=hand if dest=="hand" else 1,derived=1))
            p.update(hand=hand+int(dest=="hand"),deck=deck+int(dest=="deck"),max=3,kredits=0 if i==3 else 3)
            packet["elapsed"]=i*8
            example.observe(packet)
        replay=example.save(self.paired.manager.get_data_dir(),"test-only",6201)
        self.paired.manager._record_match(dict(id="demo",accountId="test-only",alias="独立练习席",faction="germany",factionName="德国",
                           matchId=6201,deckName="衍生与洗回演示",result="构造记录",ok=True,xpGained=0,durationSeconds=24,
                           finishedAt="2026-12-16T00:00:00Z",jjReplay=replay))

    @staticmethod
    def worker(a,match):
        return dict(accountId=a["id"],alias=a["alias"],currentMatchId=match,status="running",faction="germany",
                    factionName="德国",matchesCompleted=0,currentDeckName="构造局",elapsedSeconds=0,
                    phase="对局中",startedAt="2026-12-16T00:00:00Z",lastError=None)

    def fetch(self,endpoint):
        if endpoint=="dashboard":
            return dict(workers=self.workers,runningCount=len(self.workers),matches=[])
        return self.boards[endpoint.split("/")[1]]

    def lookup(self,*args):
        return None

    def decks(self,key,faction):
        if faction not in matching.FACTION or key not in {a["id"] for a in self.accounts["paired"][1:]}:
            raise ValueError("请使用空闲的独立演练账号")
        return matching.options(key,8102,faction,samples(faction))

    def policy(self,args):
        with self.lock:
            key=args["account"]
            action=args.get("action")
            if action not in ("manual","ai"):
                return self.sessions.change(key,args.get("revision"),action,args.get("after"))
            r=self.sessions.view().get(key)
            if not r or r["revision"]!=args.get("revision") or r["status"] not in ("running","draining"):
                raise ValueError("模拟席位状态已变化")
            self.serial+=1
            if self.sessions.settled(key,self.serial,action=="manual"):
                self.sessions.draw(key,self.decks(key,r["faction"]))
            return self.sessions.view()[key]

    def simulated_workers(self):
        result=[]
        for a in self.accounts["paired"][1:]:
            row=self.sessions.view().get(a["id"])
            if row:
                w=self.worker(a,None)
                w.update(status="running" if row["status"] in ("running","draining") else "stopped",
                         faction=row["faction"],factionName={"germany":"德国","britain":"英国","soviet":"苏联","japan":"日本","usa":"美国"}[row["faction"]],
                         matchesCompleted=row["completed"],phase="模拟结算演练",currentDeckName=row["deckName"])
                result.append(w)
        return result

    def simulate_start(self,url,change):
        batch=url.endswith("/batch-start")
        ids=change["accountIds"] if batch else [url.split("/")[-2]]
        started,errors=[],[]
        with self.lock:
            for key in dict.fromkeys(ids):
                try:
                    if key not in {a["id"] for a in self.accounts["paired"][1:]}:
                        raise ValueError("仅支持策略演练席")
                    self.sessions.queue(key,key,change["faction"],change["jj"])
                    try:
                        self.sessions.grant(key)
                        self.sessions.draw(key,self.decks(key,change["faction"]))
                    except ValueError:
                        self.sessions.release(key,error=True)
                        raise
                    started.append(next(w for w in self.simulated_workers() if w["accountId"]==key))
                except ValueError as e:
                    if not batch:
                        raise
                    errors.append(dict(accountId=key,error=str(e)))
        return dict(started=started,count=len(started),errors=errors) if batch else dict(worker=started[0])

    def request(self,source,method,url,body):
        if source=="paired" and method=="POST" and url.startswith("/api/afk/") and url.endswith(("/start","/batch-start")):
            return self.simulate_start(url,json.loads(body))
        if method=="POST" and url=="/api/console/group":
            change=json.loads(body)
            name=change["name"].strip()
            ids=change.get("accountIds",[])
            if not set(ids).issubset(a["id"] for a in self.accounts[source]):
                raise ValueError("演示账号与当前来源不一致")
            if name and name not in self.groups[source]:
                self.groups[source].append(name)
            for key in ids:
                if name:
                    self.members[source][key]=name
                else:
                    self.members[source].pop(key,None)
            return {"ok":True}
        if method!="GET":
            raise ValueError("隔离演示仅支持查看、分组和模拟战场操作")
        if url=="/api/afk/dashboard":
            if source=="service":
                return self.fetch("dashboard")
            raw=self.paired.fetch("dashboard")
            with self.lock:
                workers=[dict(self.worker(self.accounts[source][0],1000),**w) for w in raw["workers"]]+self.simulated_workers()
                return dict(raw,workers=workers,jj=self.sessions.view(),runningCount=sum(w["status"]=="running" for w in workers))
        name=self.accounts[source][0]["alias"]
        stats=dict.fromkeys(["germany","britain","japan","soviet","usa"],1)
        profile=dict(playerName=name,playerTag=0,playerId=8102 if source=="paired" else 8101,
                     gold=0,diamonds=0,dust=0,draftAdmissions=0,stars=0,seasonId=1,seasonWins=0,
                     nations=stats,nationsClaimed=stats,nationsXp=stats,claimableCrateLevel=0,
                     tutorialsFinished=[],tutorialsDone=0)
        data={
            "/api/version":{"version":"2.0.0"},
            "/api/console":dict(groups=self.groups[source],members=self.members[source],plans=[],codes=[],
                                waiting={},busy={},today=date.today().isoformat()),
            "/api/status":dict(registry=dict(exists=False,hasCredentials=False),process=dict(running=False,processes=[]),
                               accountCount=len(self.accounts[source]),backupCount=0),
            "/api/accounts":{"accounts":self.accounts[source]},
            "/api/backups":{"backups":[]},
            "/api/settings":{"settings":dict(build="27198077",language="zh",apiKey="",autoBackupOnSwitch=True,
                    gameExePath="",gameLaunchArgs="",autoRestartOnSwitch=False,afkMatchIntervalSeconds=5)},
            "/api/accounts/batch-create/status":{"items":[]},
            "/api/current/overview":dict(hasCredentials=True,profile=profile,matchedAccountAlias=name,
                                       matchedAccountId=self.accounts[source][0]["id"],stats=[],missions=[],
                                       packs=[],decks=[],freeOffers=[],claimableNations=[]),
            "/api/tasks":{"tasks":[],"active":False},
            "/api/scripts/custom":{"scripts":[]},
        }
        if url.split("?")[0] not in data:
            raise ValueError("演示中未开放该操作")
        return data[url.split("?")[0]]


async def run(args):
    with TemporaryDirectory() as folder:
        async with isolated(folder,args.port,example=True) as (server,fake,task):
            pilot=hub.lookup(handle("test-only"),1000)
            delay=pilot.delay
            async def first(ticket,seconds):
                if len(fake.sent)==1 and pilot.mode=="ai":
                    pilot.delay=delay
                    while pilot.ticket==ticket and not fake.done:
                        await asyncio.sleep(.05)
                    return
                await delay(ticket,seconds)
            pilot.delay=first
            pair=server.library.paired
            for _ in range(240):
                if task.done():
                    await task
                    return
                board=pair.fetch("accounts/test-only/battle")
                if board.get("snapshot"):
                    break
                await asyncio.sleep(.05)
            else:
                raise RuntimeError("未取得初始演示局面")
            server.library.preview=Preview(pair,board,many=args.many)
            demo_book(server.library)
            url="http://"+server.host+"/console/"
            print("隔离演示",url,flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            try:
                await asyncio.wait_for(asyncio.shield(task),args.seconds or None)
            except asyncio.TimeoutError:
                return
            if not args.seconds:
                await asyncio.Event().wait()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=0)
    parser.add_argument("--no-browser",action="store_true")
    parser.add_argument("--seconds",type=int,default=0)
    parser.add_argument("--many",action="store_true",help="增加 54 个隔离账号，用于跨页选择验收")
    try:
        asyncio.run(run(parser.parse_args()))
    except KeyboardInterrupt:
        pass
