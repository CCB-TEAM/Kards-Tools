"""Read only the local spectator feed. Never turn an observation into a playable game."""
from contextlib import closing
from hashlib import sha256
import http.client
import json
import re

from .offline import catalog, HQ_NAMES
from . import draws
from .record import require

NATIONS = {"Germany":"德国","Britain":"英国","USA":"美国","Japan":"日本","Soviet":"苏联",
           "France":"法国","Italy":"意大利","Poland":"波兰","Finland":"芬兰"}
FLAGS = {"守护":"Guard","压制":"Pinned","烟幕":"Smokescreen","动员":"Mobilize","隐蔽":"Covert","抑制":"Suppressed"}
ACTIONS = {"PC":("deploy","出牌"),"AC":("attack","攻击"),"ML":("move","移动"),
           "CS":("select","选择"),"HT":("hand_target","选择手牌"),
           "XActionStartOfTurn":("turn","回合开始"),"XActionEndOfTurn":("end","回合结束")}
for long_name, short in (("PlayCardFromHand","PC"),("AttackCard","AC"),("MoveCardToLine","ML")):
    ACTIONS["XAction"+long_name]=ACTIONS[short]

def _get(endpoint):
    with closing(http.client.HTTPConnection("127.0.0.1",3939,timeout=2)) as cli:
        cli.request("GET","/api/afk/"+endpoint)
        response=cli.getresponse()
        require(response.status==200,"观战后台未就绪")
        data=json.loads(response.read(2*1024*1024))
        require(isinstance(data,dict),"无法识别观战响应")
        return data

def number(n, high=2**53-1):
    require(type(n) is int and 0<=n<=high,"快照编号或数量无效")
    return n

def stat(n):
    require(type(n) is int and abs(n)<100000,"快照数值无效")
    return n

def face(key,side,kind="unit"):
    entry=catalog().get(key) or {}
    card=dict(key=key,side=side,name=entry.get("title_zh") or entry.get("title") or "未识别卡牌",kind=kind)
    if entry.get("official_id"):
        card["catalogId"]=entry["official_id"]
    return card

def board(data):
    """Map viewer-relative slots and public counts. Snapshot events describe no earlier states."""
    s=data["snapshot"]
    match=number(data["matchId"])
    require(isinstance(s,dict) and s.get("matchId")==match and s.get("viewer") in ("left","right"),"快照与对局不符")
    def side(raw):
        require(raw in ("left","right"),"快照缺少阵营")
        return "my" if raw==s["viewer"] else "enemy"
    revision=number(s["revision"])
    state=dict(turn=number(s["turn"]),active=side(s["active"]),winner=None,cards=[],counts={})
    if s.get("outcome") in ("left","right","draw"):
        state["winner"]="draw" if s["outcome"]=="draw" else side(s["outcome"])
    for p in s["players"]:
        who=side(p["side"])
        counts={z:number(p[z],1000) for z in ("hand","deck","discard")}
        counts.update(support=0,front=0,hidden_deck=counts["deck"],hidden_discard=counts["discard"])
        if who=="enemy":
            counts["hidden_hand"]=counts["hand"]
        state["counts"][who]=counts
        state[who]=dict(name="我方" if who=="my" else "对方",nation="未知",hq=None,
                        credits=stat(p["kredits"]),limit=number(p["max"]))
    require(len(state["counts"])==2 and len(s["cards"])<=250,"快照人数或牌数无效")
    draws.show(state,s.get("ownDeck"),s["viewer"])
    seen,concealed,faces=set(),set(),{}
    hands=0
    for c in sorted(s["cards"],key=lambda x:(number(x["position"]),number(x["id"]))):
        who,zone=side(c["side"]),c["zone"]
        cid=number(c["id"])
        # An unexpected private zone must never reach the browser, even through event labels.
        if zone not in ("front","support","hand") or (zone=="hand" and who!="my"):
            concealed.add(cid)
            continue
        require(cid not in seen,"快照卡牌重复")
        seen.add(cid)
        counts=state["counts"][who]
        if c.get("hidden"):
            concealed.add(cid)
            if zone!="hand":
                counts[zone]+=1
            continue
        role=c["kind"]
        key=c["key"]
        require(isinstance(role,str) and isinstance(c.get("title",""),str),"卡牌资料无效")
        require(re.fullmatch(r"[A-Za-z0-9_-]{1,160}",key),"卡牌编号无效")
        if role=="hq":
            p=state[who]
            require(zone=="support" and p["hq"] is None,"总部位置无效")
            p.update(hq=stat(c["defense"]),hqSlot=counts["support"],nation=NATIONS.get(c["nation"],"未知"),
                     hqName=HQ_NAMES.get(c["title"],c["title"][:30]))
            faces[cid]=dict(name=p["hqName"],kind="hq",side=who,key=key,nation=p["nation"],hqName=p["hqName"])
            continue
        kind="order" if role=="order" else "counter" if role in ("counter","countermeasure") else "unit"
        f=face(key,who,kind)
        if f["name"]=="未识别卡牌":
            f["name"]=c.get("title","")[:55] or f["name"]
        faces[cid]=f
        if zone=="hand":
            slot=hands
            hands+=1
        else:
            slot=counts[zone]
            counts[zone]+=1
        flags=[FLAGS[t] for t in c.get("flags",[]) if t in FLAGS]
        state["cards"].append(dict(f,id=str(cid),zone=zone,owner=who,role="ground" if role=="infantry" else role,
             cost=stat(c["cost"]),op=stat(c["op"]),attack=stat(c["attack"]),defense=stat(c["defense"]),slot=slot,
             moves=0,attacks=0,tags=flags,known=True,armed=False))
        if draws.derived(c.get("derived")):
            state["cards"][-1].update(extra=True,origin="衍生 #"+str(c["derived"]))
    require(all(type(state[w]["hq"]) is int for w in ("my","enemy")),"等待双方总部数据")
    require(hands<=state["counts"]["my"]["hand"],"手牌数量不一致")
    for who in ("my","enemy"):
        if state["counts"][who]["front"]:
            state["front"]=who
    rows=[]
    for event in sorted(s.get("events",[]),key=lambda e:e["id"]):
        n=number(event["id"])
        require(n<=revision and (not rows or n>rows[-1]["eventId"]),"快照行动序号无效")
        who=side(event["actor"])
        action,label=ACTIONS.get(event["kind"],("change","局面变化"))
        row=dict(eventId=n,turn=number(event["turn"]),side=who,action=action,label=label,changes=[],ids=[])
        row["changes"]=draws.changes(event.get("drawChanges"),s["viewer"],row)
        totals=event.get("deckCounts")
        if isinstance(totals,dict):
            for raw in ("left","right"):
                pair=totals.get(raw)
                if (isinstance(pair,list) and len(pair)==2 and pair[0]!=pair[1] and
                        all(type(x) is int and 0<=x<=1000 for x in pair)):
                    row["changes"].append(("我方" if raw==s["viewer"] else "对方")+f"牌库 {pair[0]} → {pair[1]}")
        for field,key in (("source","card"),("target","victim")):
            cid=event.get(field)
            if type(cid) is not int or cid in concealed:
                continue
            f=faces.get(cid)
            if not f and event.get(key) in catalog():
                f=face(event[key],who if key=="card" else ("enemy" if who=="my" else "my"))
            if not f:
                continue
            if field=="source":
                row.update(actor=f,card=str(cid),label=label+" · "+f["name"])
            else:
                target=("own-hq" if f["side"]=="my" else "hq") if f["kind"]=="hq" else str(cid)
                row.update(affected=[f],target=target,label=row["label"]+" → "+f["name"])
        rows.append(row)
    return dict(id=str(match),revision=revision,elapsed=number(data.get("elapsed",0)),state=state,rows=rows)

def result_for(matches,mid,account):
    for item in matches:
        if item.get("accountId")==account and item.get("matchId")==mid and item.get("ok"):
            result=str(item.get("result",""))
            return next((v for v in ("胜利","战败","平局") if result.startswith(v)),"已结算")
    return ""

def feed(selected,previous,fetch=None,control=None):
    """Resolve account handles from the current dashboard, without accepting URLs or raw IDs."""
    if fetch is None:
        fetch=_get
    dash=fetch("dashboard")
    seats=[]
    accounts={}
    for i,w in enumerate(dash["workers"],1):
        account=w["accountId"]
        require(re.fullmatch(r"[a-zA-Z0-9_-]{1,100}",account),"观战席位无效")
        handle=sha256(account.encode()).hexdigest()[:16]
        mid=w.get("currentMatchId")
        if mid is not None:
            mid=number(mid)
        accounts[handle]=(account,mid)
        seats.append(dict(key=handle,label=f"席位 {i} · "+("对局 "+str(mid) if mid else "空闲"),match=mid))
    active=[s["key"] for s in seats if s["match"]]
    if not selected:
        selected=active[0] if len(active)==1 else seats[0]["key"] if len(seats)==1 else ""
    reply=dict(seats=seats,selected=selected,board=None,result="",match=None)
    if selected not in accounts:
        return dict(reply,selected="",notice="请选择观战席位" if seats else "后台暂无对局")
    account,mid=accounts[selected]
    reply["match"]=mid
    if not mid:
        if previous and str(previous).isdigit():
            reply["result"]=result_for(dash.get("matches",[]),int(previous),account)
        return dict(reply,notice="后台暂无对局")
    current=fetch("accounts/"+account+"/battle")
    if current.get("matchId")!=mid or not current.get("snapshot"):
        return dict(reply,notice="等待当前对局的公开快照")
    reply["board"]=board(current)
    if control:
        pilot=control.lookup(selected,mid)
        if pilot:
            b=reply["board"]
            reply["control"]=pilot.status(b["revision"],b["state"],current["snapshot"]["viewer"])
            job=dash.get("jj",{}).get(account)
            if job and reply["control"]:
                at_limit=(job["target"] and job["completed"]+1>=job["target"]) or (job["mode"]=="minutes" and job["seconds"]<=0)
                if at_limit or job["status"]=="draining":
                    reply["control"]["after"]="本局后结束"
                else:
                    reply["control"]["after"]={"pause":"手动结算后暂停","continue":"手动结算后续排","end":"手动结算后结束"}[job["after"]]
    return reply

def observe(folder,args,paired=None):
    try:
        if args.get("op")=="watch-file":
            return dict(board=board(args["data"]))
        try:
            out=feed(args.get("seat"),args.get("previous"),paired.fetch if paired else None,paired)
            out["paired"]=bool(paired and not getattr(paired,"readonly",False))
            if paired and getattr(paired,"port",None):
                out["consolePort"]=paired.port
        except (OSError,http.client.HTTPException):
            out=dict(selected="",seats=[],match=None,board=None,result="",notice="未连接本机观战后台")
        saved=folder/"watch-last.json"
        if not paired and "source" not in args and args.get("initial") is True and not any(s["match"] for s in out["seats"]) and saved.is_file():
            # A local handoff archive is never represented as an in-progress battle.
            saved=json.loads(saved.read_bytes())
            out["archive"]=board(saved)
            out["archiveResult"]=saved.get("result") if saved.get("result") in ("战败","胜利","平局") else ""
        return out
    except (ValueError,TypeError,AttributeError,IndexError,KeyError,UnicodeError,RecursionError,OSError):
        raise ValueError("无法读取观战快照，请检查后台或快照格式") from None
