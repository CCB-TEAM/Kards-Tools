"""Local-only history. A cursor moves independently of the immutable recorded future."""
import json
from pathlib import Path
import sqlite3
import threading
import uuid
import zlib

from . import samples, offline, collection, lobby, forecast, spectate, admin
from .tools_console import Console
from .tools_worker import player_scope
from .record import normalize, parse_event, require, display, dump, digest
from .analysis import solve, options, simulate

def state_at(pack, n):
    return pack["events"][n-1]["state"] if n else pack["initial"]

def encoded(pack):
    return zlib.compress(dump(pack).encode(), 2)

def alternatives(s):
    if not s.get("analysisReady"):
        return []
    return options(s)

def simulated(s,action):
    after=simulate(s,action)
    played=[action["card"]] if action["type"] in ("deploy","order") else []
    before={c["id"]:c for c in s["cards"]}
    played.extend(c["id"] for c in after["cards"] if c["zone"]=="discard" and
                  before[c["id"]]["armed"] and before[c["id"]]["zone"]=="hand")
    return dict(id=uuid.uuid4().hex,type="frame",side=s["active"],action=action["type"],
                label=action["label"],card=action["card"],state=after,played=played,
                decision={k:action[k] for k in ("type","card","target","target2","choice","slot","beforeHq","outcome") if k in action})

def review(pack):
    # Report at most one missed win per turn, at the last proved decision.
    missed={}
    checked=unknown=0
    for i,e in enumerate(pack["events"]):
        s=state_at(pack,i)
        if e["state"].get("winner")=="my":
            missed.pop(s["turn"],None)
            continue
        if s["active"]!="my" or s.get("winner") or e["side"]!="my":
            continue
        if not s.get("analysisReady") or checked>=64:
            unknown+=1
            continue
        r=solve(s,"full",timeout_ms=100)
        checked+=1
        if r["lethal"] and r["verified"]:
            missed[s["turn"]]={"cursor":i,"turn":s["turn"],"damage":r["damage"]}
        elif not r["complete"]:
            unknown+=1
    return {"missed":list(missed.values()),"checked":checked,"unknown":unknown}

def export(pack):
    events=[]
    prev=pack["initial"]
    for i,e in enumerate(pack["events"],1):
        events.append(dict(e,seq=i,beforeHash=digest(prev),afterHash=digest(e["state"])))
        prev=e["state"]
    return dict(pack,events=events)

class Library:
    def __init__(self,folder,first="panel"):
        self.folder=Path(folder)
        self.paired=None
        self.preview=None
        self.collection_preview={}
        self.tools=Console(folder)
        Path(folder).mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock()
        self.forecast_lock=threading.Lock()
        self.db=sqlite3.connect(Path(folder)/"matches.sqlite3",check_same_thread=False)
        with self.db:
            collection.install(self.db)
            forecast.install(self.db)
            self.db.execute("""CREATE TABLE IF NOT EXISTS games(
              id TEXT PRIMARY KEY,title TEXT,kind TEXT,cursor INTEGER,steps INTEGER,
              data BLOB,rev INTEGER DEFAULT 0,updated TEXT)""")
            self.db.execute("CREATE TABLE IF NOT EXISTS session(id INTEGER PRIMARY KEY,game TEXT,mode TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS reviews(game TEXT PRIMARY KEY,steps INTEGER,data TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS branches(game TEXT PRIMARY KEY,original TEXT,origin INTEGER)")
            self.db.execute("CREATE TABLE IF NOT EXISTS preferences(name TEXT PRIMARY KEY,value TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS match_index(game TEXT PRIMARY KEY,summary TEXT)")
            self.db.execute("""CREATE TABLE IF NOT EXISTS local_frames(
                game TEXT,step INTEGER,packet BLOB,PRIMARY KEY(game,step))""")
            if not self.db.execute("SELECT game FROM session").fetchone():
                self.create(samples.example(first),first)
    def close(self):
        self.db.close()
    def select(self,key,mode=None):
        self.db.execute("""INSERT INTO session VALUES(1,?,?)
            ON CONFLICT(id) DO UPDATE SET game=excluded.game,mode=coalesce(?,session.mode)""",
                        (key,mode or "full",mode))
    def create(self,data,kind="import",cursor=0):
        p=normalize(data)
        key=uuid.uuid4().hex
        require(0<=cursor<=len(p["events"]), "无法定位新局面")
        self.db.execute("INSERT INTO games VALUES (?,?,?,?,?,?,0,datetime('now','localtime'))",
                        (key,p["title"],kind,cursor,len(p["events"]),encoded(p)))
        self.index_game(key,p)
        self.select(key)
        return key
    def index_game(self,key,p):
        if "match" not in p:
            return
        events=p["events"]
        result=state_at(p,len(events)).get("winner")
        summary=dict(p["match"],nation=p["initial"]["my"]["nation"],enemy=p["initial"]["enemy"]["nation"],
                     result=result,auto=any(e.get("driver") in ("托管","自训策略") and e["side"]=="my" for e in events))
        if result and events and isinstance(events[-1].get("at"),str):
            summary["ended"]=events[-1]["at"][:50]
        self.db.execute("INSERT OR REPLACE INTO match_index VALUES(?,?)",(key,dump(summary)))
    def current(self):
        key,kind,n,data,rev,mode=self.db.execute("""SELECT g.id,kind,cursor,data,rev,s.mode FROM games g
               JOIN session s ON g.id=s.game WHERE s.id=1""").fetchone()
        return key,kind,n,json.loads(zlib.decompress(data)),rev,mode

    def lineage(self,key):
        return self.db.execute("SELECT original,origin FROM branches WHERE game=?",(key,)).fetchone()

    def branch(self,p,key,n,route=False):
        lineage=self.lineage(key)
        source,origin=lineage if lineage and n>=lineage[1] else (lineage[0] if lineage else key,n)
        fork={k:p[k] for k in ("version","initial","build")}
        fork.update(title=p["title"][:60]+" · 分支 "+str(n),source="branch",events=p["events"][:n])
        if route:
            s=state_at(p,n)
            result=solve(s,"full")
            require(result["lethal"] and result["verified"],"无法复验该路线")
            for action in result["steps"]:
                e=simulated(s,action)
                fork["events"].append(e)
                s=e["state"]
            require(s["winner"]=="my","替代路线复验未通过")
            fork["title"]=p["title"][:60]+" · 获胜路线 "+str(n)
        child=self.create(fork,"branch",n)
        self.db.execute("INSERT INTO branches VALUES(?,?,?)",(child,source,origin))

    def request(self,a):
        if a.get("op")=="admin-decks":
            require(a.get("source")=="paired","选卡组需要独立后台")
            if self.preview is not None:
                return {"decks":self.preview.decks(a["account"],a["faction"])}
            import asyncio
            from .control.matching import load_options
            manager=getattr(self.paired,"manager",None)
            require(hasattr(getattr(manager,"sessions",None),"draw"),"请使用新版独立后台")
            return {"decks":asyncio.run(load_options(manager,a["account"],a["faction"]))}
        if a.get("op")=="admin-migration-preview":
            require(a.get("source")=="paired" and self.preview is None and hasattr(self.paired,"imports"),
                    "迁移预览需要本机新启动的独立后台")
            return self.paired.imports.check(a,preview=True)
        if a.get("op")=="admin-policy":
            require(a.get("source")=="paired","托管设置只适用于独立后台")
            if self.preview is not None:
                return self.preview.policy(a)
            sessions=getattr(getattr(self.paired,"manager",None),"sessions",None)
            require(sessions is not None,"当前后台不支持托管策略")
            return sessions.change(a["account"],a.get("revision"),a.get("action"),a.get("after"))
        if a.get("op")=="admin":
            data=admin.dispatch(a,self.paired,self.preview)
            if a["url"].partition("?")[0]=="/api/current/overview" and isinstance(data,dict):
                data.pop("jjBook",None)
                player=(data.get("profile") or {}).get("playerId")
                if data.get("hasCredentials") is True and type(player) is int and player>0:
                    key=player_scope(player)
                    if (self.tools.folder/(key+".sqlite3")).is_file():
                        with self.tools.ledger(key) as db:
                            if collection.read_note(db,"inventory")["version"]:
                                data["jjBook"]=key
            return data
        if self.preview and str(a.get("op","")).startswith("tools-"):
            raise ValueError("隔离演示不连接真实账号")
        if a.get("op")=="watch-control":
            require(a.get("source","paired")=="paired","原版后台仅支持观战")
            require(self.paired is not None,"当前后台仅支持观战，请使用可接管版对局后台")
            return self.paired.command(a)
        if a.get("op") in ("watch","watch-file","watch-replay"):
            default="paired" if self.paired else "service"
            source=a.get("source",default)
            require(source in ("paired","service"),"观战来源无效")
            target=self.paired if source=="paired" else self.preview
            require(source=="service" or target is not None,"独立后台未连接")
            if a["op"]=="watch-replay":
                require(source=="paired" and a.get("source")=="paired" and hasattr(target,"replay"),
                        "请从记录这局的独立后台打开回放")
                result=target.replay(a.get("key"))
            else:
                result=spectate.observe(self.folder,a,target)
            if self.preview:
                result["demo"]=True
            with self.lock:
                theme=self.db.execute("SELECT value FROM preferences WHERE name='tableArt'").fetchone()
                if theme:
                    result["theme"]=json.loads(theme[0])
            return result
        if a.get("op")=="forecast":
            return forecast.analyze(self,a)
        if a.get("op")=="schedule":
            from .events import schedule
            return schedule(a.get("refresh") is True)
        if str(a.get("op","")).startswith("tools-"):
            return self.tools.request(a)
        with self.lock,self.db:
            if a.get("op")=="lobby":
                return lobby.list_decks(self,a.get("scope"))
            if str(a.get("op","")).startswith("collection-"):
                scope=a.get("scope")
                if scope is not None:
                    with self.tools.ledger(scope) as book:
                        result=collection.handle(book,a,self.tools.pending.setdefault(scope,{}))
                        if a.get("op")=="collection-read":
                            result["archiveName"]=collection.read_note(book,"player")["data"].get("name")
                        return result
                return collection.handle(self.db,a,self.collection_preview)
            key,kind,n,p,rev,mode=self.current()
            op=a.get("op","read")
            msg=""
            if op!="read":
                require(a.get("id")==key and a.get("rev")==rev,"对局已更新，请刷新查看最新记录")
            if op=="export":
                require(mode=="full","不透明模式禁止导出完整局面")
                result=export(p)
                forecast.export_reports(self.db,key,result)
                return result
            if op=="local-start":
                lobby.start(self,a)
            elif op in ("open","replay","demo-replay","strategy-demo"):
                if op=="strategy-demo":
                    target=forecast.open_strategy_demo(self)
                elif op=="demo-replay":
                    row=self.db.execute("SELECT id FROM games WHERE kind='demo-replay'").fetchone()
                    if row:
                        target=row[0]
                    else:
                        path=samples.UI/"public/samples/battle-japan-replay.kardsreplay"
                        require(path.is_file(),"缺少随附的示例回放")
                        demo=json.loads(path.read_bytes())
                        demo["title"]="回放示例 · 日美训练 对 德国"
                        target=self.create(demo,"demo-replay")
                else:
                    target=a["key"]
                require(self.db.execute("SELECT 1 FROM games WHERE id=?",(target,)).fetchone(),"未找到对局")
                self.select(target)
                if op!="open":
                    self.db.execute("UPDATE games SET cursor=0,rev=rev+1 WHERE id=?",(target,))
            elif op=="sample":
                self.create(samples.example(a["key"]),a["key"])
            elif op=="import":
                self.create(a["data"])
            elif op=="theme":
                theme=a.get("theme")
                styles={"board":("board","board-wood"),"back":("nation","regiment","common"),
                        "hq":("city","bunker","crete","fortress-darwin","iwo-jima","reykjavik","supply-train","flotilla")}
                require(isinstance(theme,dict) and theme.keys()==styles.keys()
                        and all(theme[k] in values for k,values in styles.items()),"无法识别战场外观")
                self.db.execute("INSERT OR REPLACE INTO preferences VALUES('tableArt',?)",(dump(theme),))
            elif op=="sort":
                require(mode=="full" and a.get("sort") in ("cost","position"),"仅完整信息可按牌序排序")
                self.db.execute("INSERT OR REPLACE INTO preferences VALUES('deckSort',?)",(a["sort"],))
            elif op=="mode":
                require(a["mode"] in ("full","public"),"视角错误")
                self.select(key,a["mode"])
                self.db.execute("UPDATE games SET rev=rev+1 WHERE id=?",(key,))
            elif op=="seek":
                require(type(a["cursor"]) is int and 0<=a["cursor"]<=len(p["events"]),"步骤超出范围")
                self.db.execute("UPDATE games SET cursor=?,rev=rev+1 WHERE id=?",(a["cursor"],key))
            elif op in ("fork","route"):
                require(mode=="full","请先切换到完整信息")
                if kind=="local":
                    offline.branch(self,p,key,n,op=="route")
                else:
                    self.branch(p,key,n,op=="route")
            elif op in ("undo","redo","restart","back"):
                link=self.lineage(key)
                require(link,"此记录没有可恢复的推演起点")
                source,origin=link
                if op=="back":
                    self.select(source)
                    key=source
                dest=n-1 if op=="undo" else n+1 if op=="redo" else origin
                require(origin<=dest<=len(p["events"]),"已到推演边界")
                self.db.execute("UPDATE games SET cursor=?,rev=rev+1 WHERE id=?",(dest,key))
            elif op in ("append","return","act","try","local-ai","local-play"):
                if op in ("local-ai","local-play"):
                    require(kind=="local" and n==len(p["events"]),"请先回到本机对局最新一步")
                    s=state_at(p,n)
                    report=forecast.read(self.db,key,n,mode)
                    use=a.get("useForecast") is True
                    if op=="local-ai" and use:
                        require(a.get("mode")==mode and report and report["side"]==s["active"]
                                and report["best"] is not None,"当前视角还没有可采纳的胜率建议")
                        require(a.get("expectedBest",report["best"])==report["best"],"当前推荐已经改变，请重新查看")
                    require(op!="local-ai" or use or mode=="full" or s["active"]=="enemy","请先完成不透明视角模拟")
                    e=offline.advance(self.db,key,n,s,a.get("index"),"AI" if op=="local-ai" else "手动",
                                      assist=a.get("assist") is True,
                                      forecast=report if use or op=="local-play" else None)
                    if mode=="public" and s["active"]=="my" and not report:
                        e.pop("suggestion",None)
                    if e["driver"] in ("手动","采纳建议"):
                        last=next((x for x in reversed(p["events"]) if x["side"]=="my"),{})
                        if last.get("driver") in ("托管","自训策略"):
                            e["takeover"]=True
                elif op=="return":
                    require(kind=="panel" and n==len(p["events"]) and n in (5,6),"先播放至第 5 步")
                    e=samples.return_event()
                elif op in ("act","try"):
                    require(kind!="local","请使用本机对局操作")
                    require(mode=="full" and (op=="try" or kind=="branch" and n==len(p["events"])),"请从当前步骤新建独立分支")
                    s=state_at(p,n)
                    require(s.get("analysisReady") is True,"此记录尚未验证模拟规则")
                    choices=alternatives(s)
                    require(type(a.get("index")) is int and 0<=a["index"]<len(choices),"请重新选择可用的动作")
                    e=simulated(s,choices[a["index"]])
                    if kind!="branch" or n!=len(p["events"]):
                        self.branch(p,key,n)
                        key,kind,n,p,rev,mode=self.current()
                else:
                    require(kind not in ("follow","local") and "match" not in p,"此对局不接受手动追加记录")
                    e=a["event"]
                require(isinstance(e,dict) and "id" in e,"缺少动作编号")
                same=next((x for x in p["events"] if x["id"]==e["id"]),None)
                if same:
                    require(dump(same)==dump(e),"动作编号重复且内容冲突，已保留原记录")
                    msg="重复事件已忽略，卡牌数量不变"
                else:
                    require(not p.get("issue"),"请从最后可信步骤新建分支")
                    require(len(p["events"])<5000,"对局已达 5000 步限制")
                    parse_event(e,state_at(p,len(p["events"])),len(p["events"])+1,p["events"][-1] if p["events"] else None)
                    if n==len(p["events"]):
                        n+=1
                    p["events"].append(e)
                    self.index_game(key,p)
                    self.db.execute("""UPDATE games SET cursor=?,steps=?,data=?,rev=rev+1,
                        updated=datetime('now','localtime') WHERE id=?""",(n,len(p["events"]),encoded(p),key))
                    if kind!="local":
                        msg="已记入第 "+str(len(p["events"]))+" 步"
            elif op!="read":
                raise ValueError("未知的本地操作")
            key,kind,n,p,rev,mode=self.current()
            view=display(p,n,mode=="public")
            sort=self.db.execute("SELECT value FROM preferences WHERE name='deckSort'").fetchone()
            view["deckSort"]=sort[0] if mode=="full" and sort else "cost"
            theme=self.db.execute("SELECT value FROM preferences WHERE name='tableArt'").fetchone()
            if theme:
                view["theme"]=json.loads(theme[0])
            s=state_at(p,n)
            if p["source"]=="local-core":
                from . import draws
                draws.local(view,p,n,s,mode=="public")
            view["analysis"]=solve(s,mode)
            lineage=self.lineage(key)
            if lineage:
                view["origin"]=lineage[1]
            if kind=="local":
                offline.show(self.db,key,n,p,s,view,mode)
            elif mode=="full":
                view["options"]=alternatives(s)
            forecast.present(self.db,key,kind,n,p,mode,view)
            if kind in forecast.SUPPORTED:
                view["trend"]=forecast.timeline(self.db,key,n,mode)
            if mode=="full" and not p.get("issue") and state_at(p,len(p["events"])).get("winner") and kind not in ("branch","local"):
                saved=self.db.execute("SELECT data FROM reviews WHERE game=? AND steps=?",(key,len(p["events"]))).fetchone()
                if not saved and n==len(p["events"]):
                    saved=(dump(review(p)),)
                    self.db.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?)",(key,n,saved[0]))
                if saved:
                    view["review"]=json.loads(saved[0])
            games=self.db.execute("""SELECT id,title,kind,cursor,steps,updated,summary FROM games
                LEFT JOIN match_index ON game=id ORDER BY games.rowid DESC""")
            fields=("id","title","kind","cursor","steps","updated")
            history=[]
            for row in games:
                item=dict(zip(fields,row))
                if row[-1]:
                    meta=json.loads(row[-1])
                    if mode=="public":
                        meta={k:v for k,v in meta.items() if k in ("queue","deck","nation","started","revision")}
                    item["match"]=meta
                history.append(item)
            view.update(id=key,kind=kind,rev=rev,message=msg,games=history)
            return view
