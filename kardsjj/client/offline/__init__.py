"""Offline game sessions. Only trusted engine checkpoints can be used to play."""
from functools import lru_cache
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import secrets
import subprocess
import zlib

from ..klink.export_frames import catalog_lookup, normalize as localize
from ..record import dump, require, validate

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "data/offline-core/target/release/jj-local.exe"
BUILD = "Kards-Tools core 5d47571 · 本机"
# Independent training lists. These need not satisfy official deck-building limits.
LISTS = json.loads(Path(__file__).with_name("decks.json").read_bytes())
# Nonzero effect_type values in the 27198077 unit table for these two lists.
EFFECTS = {"card_unit_111th_indian_brigade":13,"card_unit_2_pounder":9}
HQ = {"德国":"card_location_berlin", "英国":"card_location_london"}
PERSONAL_HQ = {**HQ, "日本":"card_location_changchun", "苏联":"card_location_stalingrad",
               "美国":"card_location_cherbourg"}
HQ_NAMES = {"TRUK":"特鲁克","CHERBOURG":"谢尔堡","STALINGRAD":"斯大林格勒",
            "DANZIG":"但泽","ALEXANDRIA":"亚历山大港"}
SIDE = {"left":"my", "right":"enemy", "draw":"draw", None:None}

def deck(nation):
    cards=LISTS[nation]
    return ([key for key,count in cards.items() for _ in range(min(3,count))] +
            [key for key,count in cards.items() for _ in range(count-3)])

def run(payload):
    # Never take executable, data paths or environment overrides from a replay.
    try:
        result = subprocess.run([str(BIN)], input=dump(payload).encode(), cwd=BIN.parent,
            capture_output=True, timeout=35 if "forecast" in payload else 12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={k:v for k,v in os.environ.items() if not k.upper().startswith("KARDS_")})
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("本机内核未启动或超时，请检查安装。原局面已保留。") from exc
    require(not result.returncode, "内核未结算，已保留上一步。"+result.stderr.decode("utf8","replace")[:130])
    return json.loads(result.stdout)

def opening(nation, seed=None, policy=None):
    require(nation in HQ, "请选择本机训练牌组")
    other = next(n for n in HQ if n!=nation)
    return run(dict(policy=policy,setup=dict(left_deck=deck(nation),right_deck=deck(other),
        headquarters=[HQ[nation],HQ[other]],rng_profile="client",seed=seed or 100+secrets.randbelow(10000000))))

@lru_cache(maxsize=1)
def lookup():
    return catalog_lookup()

@lru_cache(maxsize=1)
def catalog():
    path=ROOT/"data/kards-rules/catalog/27198077.json"
    return {c["id"]:c for c in json.loads(path.read_bytes())["cards"]} if path.exists() else {}

def project(packet, previous=None):
    s=packet["state"]
    prior={c["id"]:c for c in previous["cards"]} if previous else {}
    pos=s["battle"]["positions"]
    visible={v["id"]:v for v in packet["visible"]}
    actor=packet["legal"][0]["cmd"]["side"] if packet["legal"] else s["active"]
    state=dict(turn=s["turn"],active=SIDE[actor],winner=SIDE[s["outcome"]],cards=[])
    for c in s["cards"]:
        uid=str(c["id"])
        detail=packet["details"][uid]
        side=SIDE[c["side"]]
        player=s["players"][int(side=="enemy")]
        key=c["definition"]
        if detail["role"]=="hq":
            nation=next(n for n,h in PERSONAL_HQ.items() if h==key)
            state[side]=dict(name="我方" if side=="my" else "对方",nation=nation,
                hqName=HQ_NAMES.get(detail["title"],detail["title"]),
                credits=player["kredits"],limit=player["max_kredits"],hq=c["defense"],hqSlot=pos[uid])
            continue
        zone=c["zone"]
        data=c.get("script") or {}
        armed=data.get("gotcha_activated",0)>0 and zone=="hand"
        kind="counter" if detail["counter"] else "order" if detail["role"]=="order" else "unit"
        desc=visible.get(c["id"],{})
        flags={"守护":"Guard","压制":"Pinned","烟幕":"Smokescreen","动员":"Mobilize"}
        tags=[flags.get(f,f) for f in desc.get("flags",[])]
        if kind=="unit" and not data.get("suppressed"):
            tags.extend(k.capitalize() for k in ("blitz","fury","deployment") if detail[k])
        state["cards"].append(dict(id=uid,key=key,name=detail["title"],side=side,
            owner=prior.get(uid,{}).get("owner") or SIDE.get(data.get("original_owner")) or side,zone=zone,kind=kind,
            role=detail["role"],cost=detail["cost"],op=detail["op"],
            slot=player["deck"].index(c["id"]) if zone=="deck" else pos.get(uid,c["id"]),
            attack=c["attack"],defense=c["defense"],moves=c["moves"],attacks=c["attacks"],
            armor=detail["armor"] if not data.get("suppressed") else 0,armed=armed,tags=tags,
            effectType=0 if data.get("suppressed") else EFFECTS.get(key,0),
            known=zone in ("support","front","discard") and not desc.get("hidden")))
    present={c["id"] for c in state["cards"]}
    for uid,c in prior.items():
        if uid not in present:
            state["cards"].append(dict(c,zone="removed",armed=False,known=False))
    localize(state,lookup())
    for c in state["cards"]:
        entry=catalog().get(c["key"])
        if entry:
            c.update(name=entry["title_zh"] or c["name"],catalogId=entry["official_id"])
    validate(state)
    return state

def candidate_names(packet, cards):
    selection=packet["state"]["battle"].get("pending_selection") or {}
    prompt=selection.get("pending",{}).get("prompt") or {}
    names=[]
    for item in prompt.get("candidates",[]):
        key=str(item["id"])
        if item["type"]=="instance":
            names.append(cards.get(key,{}).get("name","候选牌"))
        else:
            entry=catalog().get(key,{})
            title=entry.get("title") or packet.get("offers",{}).get(key)
            by_id,by_title=lookup()
            local=by_id.get(key.removeprefix("card_event_").removeprefix("card_unit_")) or by_title.get(title)
            names.append(entry.get("title_zh") or (local or {}).get("name") or title or key)
    return names

def describe(p, s, packet=None, *, own_hq="1", choice_count=0):
    cmd=p["cmd"]
    kind=cmd["kind"]
    if kind=="end_turn":
        return dict(type="end",card="",label="结束回合",cost=0)
    cards={c["id"]:c for c in s["cards"]}
    cid=str(cmd["card_id"])
    c=cards.get(cid,{"kind":"unknown","name":"效果"})
    if kind=="deploy" and c["kind"]!="unit":
        kind="order"
    verb={"deploy":"部署","order":"使用","attack":"攻击","move":"前移",
          "hand_target":"选择","select":"选择"}[kind]
    if c["kind"]=="counter":
        verb="撤销反制" if c["armed"] else "布置反制"
    opt=dict(type=kind,card=cid if cid in cards else "",label=verb+" · "+c["name"],cost=p["cost"])
    if kind=="select":
        names=candidate_names(packet,cards) if packet else []
        i=cmd["target_id"]
        opt.update(choice=i,candidates=names)
        opt["label"]+=" → "+("跳过" if i<0 else f"第 {i+1} 项"+(" · "+names[i] if i<len(names) else ""))
        return opt
    if kind=="deploy" or kind=="order":
        count=packet["details"].get(cid,{}).get("choices",0) if packet else choice_count
        if count>1 or p["choice"]:
            opt.update(choice=p["choice"],choiceCount=count)
            opt["label"]+=f" · 选项 {p['choice']+1}"
    for field,uid in (("target",cmd["target_id"]),("target2",cmd.get("second_target_id",0))):
        if not uid:
            continue
        target=str(uid)
        if target in cards:
            label=cards[target]["name"]
            opt[field]=target
        elif target in ("1","41"):
            label="我方总部" if target==own_hq else "敌方总部"
            opt[field]="own-hq" if target==own_hq else "hq"
        else:
            label="后续目标"
        opt["label"]+=" → "+label
    pos=p["slot"]
    if pos is not None:
        hq=s[s["active"]]["hqSlot"]
        opt.update(slot=pos-int(kind=="deploy" and pos>hq),beforeHq=kind=="deploy" and pos<=hq)
        opt["label"]+=" · 第 "+str(pos+1)+" 位"
    return opt

def analysis(packet,state):
    r=packet["search"]
    steps=[]
    for step in (r or {}).get("steps",[]):
        opt=describe(step["play"],state)
        steps.append(dict(opt,**{k:step[k] for k in ("before","after","hq","damage")}))
    win=bool(r and r["win"])
    complete=bool(r and r["complete"])
    reason=("对局已结束" if state["winner"] else "等待我方回合" if state["active"]=="enemy"
            else "已从当前局面独立复验获胜路线" if win else "本回合全部分支均已排除斩杀" if complete
            else "搜索预算用尽或存在未验证分支，不能排除斩杀")
    return dict(status="confirmed" if win else "none" if complete else "unknown",
        damage=(r or {}).get("damage",0),possibleDamage=0,complete=complete,verified=win,
        reasons=[reason],conditions=[],steps=steps,nodes=(r or {}).get("nodes",0),
        elapsedMs=(r or {}).get("ms",0))

def save(db,key,n,p):
    db.execute("INSERT INTO local_frames VALUES(?,?,?)",(key,n,zlib.compress(dump(p).encode(),1)))

def load(db,key,n):
    row=db.execute("SELECT packet FROM local_frames WHERE game=? AND step=?",(key,n)).fetchone()
    require(row,"缺少内核检查点，不能继续操作")
    return json.loads(zlib.decompress(row[0]))

def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

def start(lib,nation,seed=None,*,cards=None,queue="training",title="",version=0,main="",ally="",model=None,opponent=None):
    weights=model["weights"] if model else None
    if cards is None:
        p=opening(nation,seed,weights)
    else:
        other=opponent or next(n for n in LISTS if n!=nation)
        p=run(dict(policy=weights,setup=dict(left_deck=cards,right_deck=deck(other),
                   headquarters=[PERSONAL_HQ[nation],HQ[other]],rng_profile="client",
                   seed=seed or 100+secrets.randbelow(10000000)),
                   factions=dict(main=[main,"Germany" if other=="德国" else "Britain"],ally=[ally,""])))
    state=project(p)
    match=dict(queue=queue,deck=title or nation+"训练组",revision=version,started=timestamp(),
               ai="Kards-Tools 5d47571",client="27198077",ally=ally)
    if model:
        match["ai"]=model["version"]+" · "+str(model["played"])+" 局"
        if model.get("rounds"):
            match["ai"]+=" · 筛选 "+str(model["rounds"])+" 轮"
        p["learner"]=dict(name=match["ai"],weights=weights)
    title="本机对局 · "+(title or nation)+" 对 "+state["enemy"]["nation"]
    key=lib.create(dict(version=1,source="local-core",title=title,build=BUILD,initial=state,events=[],match=match),"local")
    lib.select(key,"full")
    p["roster"]=sorted(cards if cards is not None else deck(nation))
    save(lib.db,key,0,p)
    return key

def advance(db,key,n,state,index,actor,expected=None,assist=False,forecast=None):
    p=load(db,key,n)
    require(not state["winner"],"对局已结束")
    if actor=="AI":
        index=forecast["best"] if forecast else p["best"]
        require(index is not None, "AI 暂无可执行建议，已保留当前局面。")
    elif actor=="复验":
        require(expected in p["legal"],"该路线已不能复验")
        index=p["legal"].index(expected)
    else:
        require(state["active"]=="my","正在等待对方行动")
    require(type(index) is int and 0<=index<len(p["legal"]),"请选择当前合法行动")
    play=p["legal"][index]
    option=describe(play,state,p)
    nxt=run(dict(state=p["state"],play=play,policy=(p.get("learner") or {}).get("weights")))
    if "learner" in p:
        nxt["learner"]=p["learner"]
    new=project(nxt,state)
    validate(new,state)
    prior={c["id"]:c for c in state["cards"]}
    played=[c["id"] for c in new["cards"] if c["zone"] in ("support","front","discard")
            and prior.get(c["id"],{}).get("zone")=="hand"
            and (c["id"]==option["card"] or prior[c["id"]]["armed"])]
    generated=[c["id"] for c in new["cards"] if c["id"] not in prior]
    driver=("对手" if state["active"]=="enemy" else "采纳建议" if actor=="AI" and assist else
            "托管" if actor=="AI" else actor)
    event=dict(id="local-"+str(n+1),type="frame",side=state["active"],action=option["type"],
               label=actor+" · "+option["label"],state=new,played=played,decision=option,operator=actor,
               at=timestamp(),driver=driver,generated=generated,random=nxt.get("random",[]))
    if option["card"]:
        event["card"]=option["card"]
    event["playedIndex"]=index
    if actor=="AI" and not forecast and p.get("policy_used"):
        event["driver"]="自训策略"
        event["policy"]=p["learner"]["name"]
        event["label"]="自训策略 · "+option["label"]
    if forecast:
        event["model"]=dict(mode=forecast["mode"],version=forecast["version"],samples=forecast["samples"],
                            recommended=forecast["best"])
        if forecast["best"] is not None:
            event["suggestion"]=describe(p["legal"][forecast["best"]],state,p)
    elif state["active"]=="my" and p["best"] is not None:
        event["suggestion"]=describe(p["legal"][p["best"]],state,p)
    r=p["search"]
    if r is not None:
        event["checked"]=r["complete"] or r["win"]
        if r["win"]:
            event["winningDamage"]=r["damage"]
    save(db,key,n+1,nxt)
    return event

def review(pack):
    missed={}
    checked=unknown=0
    prev=pack["initial"]
    for i,e in enumerate(pack["events"]):
        after=e["state"]
        if prev["active"]=="my":
            if e.get("checked"):
                checked+=1
            else:
                unknown+=1
            if e.get("winningDamage") is not None:
                turn=prev["turn"]
                missed[turn]=dict(cursor=i,turn=turn,damage=e["winningDamage"])
            if after["winner"]=="my":
                missed.pop(prev["turn"],None)
        prev=after
    return dict(missed=list(missed.values()),checked=checked,unknown=unknown)

def branch(lib,pack,key,n,route):
    p=load(lib.db,key,n)
    fork=dict(pack,events=pack["events"][:n],title=pack["title"][:45]+(" · 获胜路线 " if route else " · 推演 ")+str(n))
    child=lib.create(fork,"local",n)
    lib.db.execute("INSERT INTO branches VALUES(?,?,?)",(child,key,n))
    lib.db.execute("INSERT INTO local_frames SELECT ?,step,packet FROM local_frames WHERE game=? AND step<=?",(child,key,n))
    lib.db.execute("INSERT INTO forecasts SELECT ?,step,mode,version,body FROM forecasts WHERE game=? AND step<=?",(child,key,n))
    if route:
        require(p["search"] and p["search"]["win"],"没有已复验的路线")
        state=fork["events"][-1]["state"] if n else fork["initial"]
        for step in p["search"]["steps"]:
            e=advance(lib.db,child,len(fork["events"]),state,None,"复验",step["play"])
            fork["events"].append(e)
            state=e["state"]
        require(state["winner"]=="my","替代路线结算未通过")
        from ..library import encoded
        lib.db.execute("UPDATE games SET steps=?,data=? WHERE id=?",(len(fork["events"]),encoded(fork),child))
        lib.index_game(child,fork)

def show(db,key,n,pack,state,view,mode):
    p=load(db,key,n)
    live=n==len(pack["events"]) and not state["winner"]
    view["local"]=dict(live=bool(live))
    view["options"]=[]
    if mode=="full":
        view["local"]["seed"]=p["state"]["seed"]
        if "learner" in p:
            view["local"]["strategy"]=p["learner"]["name"]
        view["analysis"]=analysis(p,state)
        if pack["events"] and pack["events"][-1]["state"]["winner"]:
            view["review"]=review(pack)
    else:
        view["analysis"]["reasons"]=["此视角隐藏了牌序和敌方手牌。本机对局仅在完整信息下提供斩杀路线。"]
    if live and state["active"]=="my":
        opts=[describe(a,state,p) for a in p["legal"]]
        if mode=="public":
            # Substitute the same viewer-local aliases already issued by record.project.
            visible={(c["side"],c["zone"],c["slot"]):c["id"] for c in view["state"]["cards"]}
            aliases={c["id"]:visible.get((c["side"],c["zone"],c["slot"])) for c in state["cards"]}
            for o in opts:
                for name in ("card","target","target2"):
                    if o.get(name) in aliases:
                        o[name]=aliases[o[name]]
        else:
            view["local"]["best"]=p["best"]
        view["options"]=opts
