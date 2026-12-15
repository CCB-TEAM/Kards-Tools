"""Selected Kards-Tools operations. No credentials, arbitrary URLs or script runner."""
from contextlib import closing, contextmanager
import hashlib
import http.client
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time
from uuid import uuid4

from . import collection, inventory
from .record import require,dump
from .tools_worker import BASE, permitted, player_scope

PYTHON = BASE/".venv/Scripts/python.exe"
NATIONS = {"Germany":"德国","Britain":"英国","USA":"美国","Soviet":"苏联","Japan":"日本"}
# Only translate preset identifiers observed in the game for this country pair.
PRESET_TITLES = {
    (3,9,"__deck_japan_level_12"):"空中优势",
    (3,1,"Japan Starter"):"日本初始",
    (4,5,"Soviet Starter"):"苏联初始",
    (2,6,"Britain Starter"):"英国初始",
    (1,7,"German Starter"):"德国初始",
    (5,2,"USA Starter"):"美国初始",
}
CLAIMS = {"crate":"/current/claim-crate","login":"/current/login-reward/claim",
          "nation":"/current/claim-nation-reward","free":"/current/store/claim-free"}


class IdentityChanged(ValueError):
    pass


def send(source,path,body=None,*,refresh=False,current=None,scope=None):
    method="GET" if body is None else "POST"
    require(permitted(method,path),"未开放该操作")
    try:
        if source=="local":
            require(PYTHON.exists(),"缺少本机 Kards-Tools 2.0 运行环境，请查看客户端说明")
            msg=dict(method=method,path=path,body=body,query={"refresh":"true"} if refresh else {},current=current,scope=scope)
            worker=Path(__file__).with_name("tools_worker.py")
            p=subprocess.run([str(PYTHON),"-I","-B",str(worker)],input=dump(msg).encode(),
                             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=90,
                             creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            result=json.loads(p.stdout)
            status,out=result["status"],result.get("data")
        else:
            require(path!="/current/inventory","个人收藏同步仅支持独立后台")
            require(source=="service" and path!="/current/store/claim-free","此服务无法保证免费领取不使用货币")
            # Only the local console, no system proxy, redirects or caller-specified URLs.
            with closing(http.client.HTTPConnection("127.0.0.1",3939,timeout=60)) as cli:
                cli.request(method,"/api"+path+("?refresh=true" if refresh else ""),
                            None if body is None else dump(body).encode(),{"Content-Type":"application/json"})
                response=cli.getresponse()
                status=response.status
                out=json.loads(response.read(4*1024*1024)) if status==200 else None
    except (OSError,subprocess.SubprocessError,http.client.HTTPException,KeyError,json.JSONDecodeError,UnicodeError):
        raise ValueError("后台未响应，请检查连接。已提交的领取请先刷新核对，不要直接重试。") from None
    if path=="/current/inventory" and status==409:
        raise IdentityChanged("收藏身份不一致，请重新连接后台")
    if status!=200:
        raise ValueError({400:"后台未接受请求，请刷新状态",401:"登录未通过，请核对本机登录状态及后台授权配置",
                          403:"后台未授权此操作",409:"账号已切换或忙碌，请重新连接",
                          503:"本机后台无法完成请求，请检查版本或配置"}.get(status,"后台请求失败，请重新核对"))
    require(isinstance(out,dict),"无法识别 Kards-Tools 响应")
    return out


def number(v):
    return v if type(v) is int and v>=0 else None


def title(v,fallback):
    if not isinstance(v,str) or "@" in v or not v.isprintable():
        return fallback
    return v.strip()[:40] or fallback


def profile(raw):
    raw=raw if isinstance(raw,dict) else {}
    return dict(name=title(raw.get("playerName"),"未读取角色名"),
                **{k:number(raw.get(k)) for k in ("gold","diamonds","dust","draftAdmissions",
                   "stars","unopenedPacksCount","pendingMissionsCount")})


def account_view(raw):
    return dict(id=raw["id"],alias=title(raw.get("alias"),"已保存账号"),active=raw.get("isActive") is True,
                **profile(raw.get("profile")))


def offers(data,local):
    p=data["profile"]
    result={}
    def add(key,kind,label,body,enabled=True):
        result[key]=(kind,body,dict(key=key,label=label,enabled=enabled))
    if number(p.get("claimableCrateLevel")):
        add("crate","crate","军需箱 · 等级 "+str(p["claimableCrateLevel"]),{})
    daily=p.get("newPlayerLoginReward") or {}
    day=number(daily.get("day"))
    if daily.get("claimable") is True and day is not None and day<8:
        add("login","login","新手登录奖励 · 第 "+str(day+1)+" 天",{})
    for row in data.get("claimableNations",[]):
        n,level=row.get("faction"),number(row.get("nextLevel"))
        if n in NATIONS and level and level<=(number(row.get("currentLevel")) or 0):
            add("nation-"+n,"nation",NATIONS[n]+" · 等级 "+str(level),{"faction":n,"level":level})
    for o in data.get("freeOffers",[]):
        idx=number(o.get("offerId"))
        if not idx or o.get("claimable") is not True:
            continue
        explicit=any(v in ("gold","diamonds","real") for v in o.get("freeCurrencies") or [])
        add("free-"+str(idx),"free","商店 · "+title(o.get("title"),"免费商品"),{"offerId":idx},local and explicit)
    return result


def parse_decks(data):
    result={}
    for i,row in enumerate(data.get("decks") or []):
        if not isinstance(row,dict):
            continue
        name=title(row.get("name"),"卡组 "+str(i+1))
        label=str(row.get("id",""))
        key=uuid4().hex
        view=dict(key=key,title=name,issue="",missing=0)
        try:
            require(re.fullmatch(r"[0-9]{1,20}",label),"缺少卡组编号")
            item=collection.decode(row.get("deck_code"))
            code=collection.encode(**item)
            main,ally=item["main"],item["ally"]
            view.update(main=main,ally=ally,title=PRESET_TITLES.get((main,ally,name),name))
        except ValueError as error:
            view.update(issue="未取得有效卡组码" if "粘贴" in str(error) else str(error))
            item,code=None,None
        result[key]=(view,label,code,item)
    return result


def selected(args,items):
    keys=args.get("keys")
    require(isinstance(keys,list) and 0<len(keys)<=len(items) and
            all(isinstance(k,str) and k in items for k in keys) and len(keys)==len(set(keys)),
            "请选择当前列出的项目")
    return keys


class Console:
    def __init__(self,folder,transport=send):
        self.folder=Path(folder)/"players"
        self.transport=transport
        self.lock=threading.Lock()
        self.pending={}
        self.clear()

    def clear(self):
        self.source=self.token=self.current=self.scope=self.name=None
        self.accounts,self.decks,self.rewards={},{},{}
        self.started=0

    @contextmanager
    def ledger(self,scope,create=False):
        require(isinstance(scope,str) and re.fullmatch("[0-9a-f]{32}",scope),"未知的卡组档案")
        path=self.folder/(scope+".sqlite3")
        if create:
            self.folder.mkdir(parents=True,exist_ok=True)
        require((create or path.is_file()) and not path.is_symlink(),"当前没有这份档案")
        with closing(sqlite3.connect(path)) as db,db:
            collection.install(db)
            yield db

    def books(self):
        items=[]
        for f in self.folder.glob("*.sqlite3"):
            if not re.fullmatch("[0-9a-f]{32}",f.stem) or f.is_symlink():
                continue
            with self.ledger(f.stem) as db:
                name=collection.read_note(db,"player")["data"].get("name")
                if name:
                    items.append(dict(key=f.stem,name=name))
        for b in items:
            b["name"]+=" · "+b["key"][:5]
        return items

    def call(self,path,*args,**kwargs):
        return self.transport(self.source,path,*args,**kwargs)

    def status(self):
        reg=self.call("/status").get("registry") or {}
        return reg.get("deviceIdHash") if reg.get("hasCredentials") and isinstance(reg.get("deviceIdHash"),str) else None

    def ensure(self):
        if not self.current or self.status()!=self.current:
            self.clear()
            raise ValueError("本机登录已变化，请重新连接")

    def list_accounts(self):
        return {row["id"]:account_view(row) for row in self.call("/accounts").get("accounts",[])
                if isinstance(row,dict) and isinstance(row.get("id"),str)
                and re.fullmatch("[A-Za-z0-9_-]{1,96}",row["id"])}

    def connect(self,a):
        self.clear()
        require(a.get("source") in ("local","service"),"请选择后台来源")
        self.source=a["source"]
        self.current=self.status()
        self.accounts=self.list_accounts()
        self.token=uuid4().hex
        self.started=time.monotonic()
        return dict(token=self.token,active=bool(self.current),accounts=list(self.accounts.values()))

    def overview(self):
        self.ensure()
        data=self.call("/current/overview",refresh=True)
        self.ensure()
        p=data.get("profile") or {}
        require(data.get("hasCredentials") is True and number(p.get("playerId")),"未读取到本机已登录的游戏账号")
        scope=player_scope(p["playerId"])
        if self.scope and scope!=self.scope:
            self.clear()
            raise ValueError("角色已切换，请重新连接")
        return data,scope

    def login(self):
        data,scope=self.overview()
        synced=None
        warning=""
        if self.source=="local":
            try:
                raw=self.call("/current/inventory",current=self.current,scope=scope)
                if raw.get("scope")!=scope:
                    raise IdentityChanged("收藏身份不一致，请重新连接后台")
                synced=inventory.normalize(raw,collection.catalog()["cards"])
            except IdentityChanged:
                self.clear()
                raise
            except ValueError:
                warning="未能完整读取收藏和表情。已保留记录，重新读取成功前暂停加牌、复制和表情选择。"
            self.ensure()
        else:
            warning="此连接仅使用原有收藏记录。同步收藏与表情请选择独立后台 2.0。"
        info=profile(data["profile"])
        self.scope,self.name=scope,info["name"]
        self.decks=parse_decks(data)
        self.rewards=offers(data,self.source=="local")
        with self.ledger(scope,True) as db:
            collection.write_note(db,"player",dict(version=0,data={"name":self.name}))
            if synced is not None:
                collection.sync_inventory(db,synced)
                self.pending.pop(scope,None)
            elif self.source=="local":
                previous=collection.read_note(db,"inventory")
                previous["data"]["unavailable"]=True
                collection.write_note(db,"inventory",previous)
                self.pending.pop(scope,None)
            record=collection.read_note(db,"inventory")["data"]
            summary=record.get("summary")
            unavailable=record.get("unavailable",False)
            owned=collection.owned_cards(db)
            for view,_,_,item in self.decks.values():
                if item:
                    view["missing"]=sum(max(0,n-collection.amount(owned,k)) for k,n in item["cards"].items())
        self.token=uuid4().hex
        self.started=time.monotonic()
        return dict(token=self.token,scope=scope,profile=info,decks=[v[0] for v in self.decks.values()],
                    inventory=summary,inventoryWarning=warning,unavailable=unavailable,
                    rewards=[o[2] for o in self.rewards.values()],
                    missions=[number(m.get("counter")) for m in data.get("missions",[])
                              if not m.get("canceled") and not m.get("completed_date")])

    def store_decks(self,a):
        keys=selected(a,self.decks)
        require(self.scope and all(self.decks[k][3] for k in keys),"包含无法解析的卡组")
        results=[]
        with self.ledger(self.scope) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS origins(
                remote TEXT PRIMARY KEY, local TEXT, fingerprint TEXT)""")
            for k in keys:
                view,remote,code,item=self.decks[k]
                name=view["title"]
                fp=hashlib.sha256(dump([name,code]).encode()).hexdigest()
                prev=db.execute("SELECT local,fingerprint FROM origins WHERE remote=?",(remote,)).fetchone()
                if prev and prev[1]==fp:
                    results.append(dict(label=name,state="已记录，未重复导入"))
                    continue
                local=prev[0] if prev else uuid4().hex
                payload=dump(dict(**item,code=code,title=name))
                version=db.execute("SELECT coalesce(max(version),0)+1 FROM deck_versions WHERE key=?",(local,)).fetchone()[0]
                db.execute("INSERT INTO deck_versions VALUES(?,?,?,datetime('now','localtime'))",(local,version,payload))
                db.execute("INSERT OR REPLACE INTO origins VALUES(?,?,?)",(remote,local,fp))
                results.append(dict(label=name,state="已记录版本 "+str(version)))
        return {"results":results}

    def refresh_accounts(self,a):
        keys=selected(a,self.accounts)
        fresh=self.list_accounts()
        require(all(k in fresh for k in keys),"账号列表已变化，请重新连接")
        results=[]
        for k in keys:
            try:
                entry=self.call("/accounts/"+k+"/refresh",{})["account"]
                require(entry.get("id")==k and isinstance(entry.get("profile"),dict),"账号资料不匹配")
                self.accounts[k]=account_view(entry)
                state="已刷新"
            except (ValueError,KeyError,TypeError,AttributeError):
                state="刷新失败，请核实登录状态"
            results.append(dict(label=self.accounts[k]["alias"],state=state))
        return dict(results=results,accounts=list(self.accounts.values()))

    def claim(self,a):
        keys=selected(a,self.rewards)
        require(a.get("confirm") is True and self.scope and all(self.rewards[k][2]["enabled"] for k in keys),
                "请核对已选且支持领取的奖励")
        current,_=self.overview()
        live=offers(current,self.source=="local")
        require(all(self.rewards[k]==live.get(k) for k in keys),"奖励清单已变化，请刷新后核对")
        # Consume the preview first. Never replay a possibly committed claim on timeout.
        self.rewards={}
        results=[]
        stopped=False
        for k in keys:
            kind,body,view=live[k]
            state="未执行"
            if not stopped:
                try:
                    self.ensure()
                    res=self.call(CLAIMS[kind],body,current=self.current)
                    require(res.get("ok") is not False and res.get("success") is not False and
                            not res.get("error"),"后台没有确认领取")
                    require(kind!="free" or res.get("claimed")==1,"商店没有确认领取")
                    state="后台已受理"
                except ValueError:
                    state="结果未确认，已停止，请刷新核对"
                    stopped=True
            results.append(dict(label=view["label"],state=state))
        return {"results":results}

    def request(self,a):
        require(self.lock.acquire(blocking=False),"后台正在处理上一项操作，请稍后再试")
        try:
            op=a["op"]
            if op=="tools-books":
                return {"books":self.books(),"installed":PYTHON.exists()}
            if op=="tools-connect":
                return self.connect(a)
            if op=="tools-disconnect":
                if self.token and self.token==a.get("token"):
                    self.clear()
                return {}
            require(self.token and self.token==a.get("token") and time.monotonic()-self.started<900,
                    "连接已更新或过期，请重新连接后台")
            if op=="tools-login":
                return self.login()
            if op=="tools-import":
                return self.store_decks(a)
            if op=="tools-refresh":
                return self.refresh_accounts(a)
            if op=="tools-claim":
                return self.claim(a)
            raise ValueError("未知的后台操作")
        except (TypeError,KeyError,AttributeError,IndexError,sqlite3.Error):
            raise ValueError("后台数据不完整，请重新读取") from None
        finally:
            self.lock.release()
