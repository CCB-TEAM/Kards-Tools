"""Independent, versioned pre-decision estimates for the tracker and local driver."""
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import zlib

from . import offline
from .record import digest, dump, project, require

VERSION="continuation-2"
MODES=("full","public")
SUPPORTED=("local","demo-replay","strategy-demo")
SAMPLE_TARGETS=(12,48)

@lru_cache(maxsize=1)
def demo():
    path=Path(__file__).with_name("offline")/"demo-frames.z"
    require(path.is_file(),"示例缺少已核实的分析局面")
    frames=json.loads(zlib.decompress(path.read_bytes()))
    frames[0]["roster"]=sorted(c["definition"] for c in frames[0]["state"]["cards"]
                                if c["side"]=="left" and c["id"]!=1)
    return frames

def pool(known, exposed, size):
    """Only the declared multiset, revealed cards and zone counts may influence this prior."""
    require(known or not size,"没有可用的公开牌组模型")
    unseen=sorted((Counter(known)-Counter(exposed)).elements())
    # A generated or transformed card can make a perfect subtraction impossible.
    # Fill that uncertainty from the prior, never from the actual hidden zone.
    while len(unseen)<size:
        unseen.extend(sorted(known))
    return unseen

def public_input(packet,state,roster,remaining=None):
    require(state["active"]=="my","不透明模式不推测对手的可选行动")
    view=project(state,True,{})
    counts=view["counts"]
    require(not any(counts["enemy"]["hidden_"+z] for z in ("support","front")),
            "存在未公开战场单位，无法安全还原")
    raw=packet["state"]
    visible={int(c["id"]):c for c in state["cards"] if c["zone"] not in ("deck","removed")
             and (c["side"]=="my" or (c["known"] and c["zone"]!="hand"))}
    allowed=set(visible)|{1,41}
    seen={side:[c["key"] for c in visible.values() if c["owner"]==side] for side in ("my","enemy")}
    hand=counts["enemy"]["hand"]
    left,right=counts["my"]["deck"],counts["enemy"]["deck"]
    enemy=state["enemy"]["nation"]
    require(enemy in offline.LISTS,"没有该对手的公开训练组模型")
    # The observed multiset includes disclosed copies shuffled back. An unknown
    # insertion uses the prior rather than the engine's private deck order.
    mine=sorted(remaining) if remaining is not None and len(remaining)==left else pool(roster,seen["my"],left)
    unknown=dict(mine=mine,opponent=pool(offline.deck(enemy),seen["enemy"],hand+right),
                 hand=hand,remaining=left,enemy_deck=right)
    clean={k:raw[k] for k in ("schema_version","catalog_hash","rules_version","turn","active","revision")}
    clean.update(seed=1,cards=[],players=[],logic_random=None,outcome=None)
    for side in ("my","enemy"):
        pl=state[side]
        clean["players"].append(dict(kredits=pl["credits"],max_kredits=pl["limit"],fatigue=0,deck=[]))
    battle=dict(positions={},spawn_turn=state["turn"],spawn_count=0,delayed=[],client_random=None,
                starting_hq_defense=[20,20],starting_side="left",start_game_ran=True)
    battle["spawn_count"]=max((uid%1000 for uid in visible if uid//1000==state["turn"]),default=0)
    clean["battle"]=battle
    for card in raw["cards"]:
        uid=card["id"]
        if uid not in allowed:
            continue
        c={k:card[k] for k in ("id","definition","side","zone","attack","defense","moves","attacks")}
        # Disallow memory, remembered targets, previous draws and hidden triggers.
        script=card.get("script") or {}
        stats={k:script[k] for k in ("attack_buff","defense_buff","max_defense","pinned_turns","attacks_made",
               "suppressed","kredit_buff","operation_buff","gotcha_activated") if type(script.get(k)) in (int,bool)}
        c["script"]=dict(attack_buff=0,defense_buff=0,suppressed=False)
        c["script"].update(stats)
        clean["cards"].append(c)
        if uid in (1,41):
            slot=state["my" if uid==1 else "enemy"]["hqSlot"]
        else:
            disclosed=visible[uid]
            slot=disclosed["slot"]
            if c["zone"]=="support" and slot>=state[disclosed["side"]]["hqSlot"]:
                slot+=1
        battle["positions"][str(uid)]=slot
    b=raw["battle"]
    for name in ("entered_this_turn","attacked_this_turn"):
        battle[name]=[i for i in b.get(name,[]) if i in allowed]
    # A public choice must belong to the viewer and only reference disclosed instances.
    if b.get("pending_selection"):
        choice=b["pending_selection"]
        prompt=choice["pending"]["prompt"]
        require(prompt["owner"]=="left" and prompt["source"] in allowed and
                all(c["type"]=="definition" or c["id"] in allowed for c in prompt["candidates"]),
                "选项涉及未公开的牌，暂停估算")
        battle["pending_selection"]={k:choice[k] for k in ("pending","effects","chosen") if k in choice}
        require(choice.get("chosen") in allowed|{None,0},"选择目标未公开")
    if b.get("pending_hand"):
        require(b["pending_hand"]["source"] in allowed,"手牌选择来源未公开")
        battle["pending_hand"]=b["pending_hand"]
    for play in packet["legal"]:
        a=play["cmd"]
        require(a["side"]=="left" and (not a["card_id"] or a["card_id"] in allowed) and
                (a["kind"]=="select" or not a["target_id"] or a["target_id"] in allowed) and
                (not a.get("second_target_id") or a["second_target_id"] in allowed),"合法行动包含隐藏目标")
    return dict(state=clean,unknown=unknown)

def distinct_label(opt,state,public):
    # Indicate which of several identical visible cards is being played or targeted.
    visible=[c for c in state["cards"] if c["zone"] not in ("deck","removed")
             and (not public or c["side"]=="my" or c["known"])]
    result=opt["label"]
    for field in ("card","target","target2"):
        c=next((c for c in visible if c["id"]==opt.get(field)),None)
        if not c or sum(x["name"]==c["name"] for x in visible)<2:
            continue
        zone={"hand":"手牌","support":"支援","front":"前线","discard":"弃牌"}.get(c["zone"],"")
        index=c["slot"]+1
        if c["zone"]=="support" and c["slot"]>=state[c["side"]]["hqSlot"]:
            index+=1
        side="己" if c["side"]=="my" else "敌"
        prefix=" · " if field=="card" else " → "
        result=result.replace(prefix+c["name"],prefix+c["name"]+f"〔{side}{zone}{index}〕",1)
    return result

def effects(delta,count,side):
    if not count or len(delta)!=5:
        return ""
    labels=(("我方总部","对方总部","我方单位","对方单位","我方手牌") if side=="my" else
            ("对方总部","我方总部","对方单位","我方单位","对方手牌"))
    parts=[f"{label} {value/count:+.1f}" for label,value in zip(labels,delta) if value]
    return "首步平均　"+" · ".join(parts) if parts else ""

def rank(rows,mode,side,samples,proof=None,prior=None):
    # Compare equally budgeted alternatives conservatively. A failed trial never
    # becomes a win and a failed branch cannot buy a better recommendation.
    def score(r):
        return (r["index"]==proof,r["completed"]*2>=samples,r["wins"],-r["failed"],-r["limited"],r["draws"],
                r["instant"],r["index"]==prior,r["type"]!="end",-r["index"])
    rows.sort(key=score,reverse=True)
    eligible=[r for r in rows if r["index"]==proof or r["completed"]*2>=samples]
    first=eligible[0] if eligible else None
    for r in rows:
        done=r["completed"]
        if r["index"]==proof:
            reason="本回合斩杀路线已独立复验，优先执行"
        elif not done:
            reason="没有有效终局，暂不估算"
        elif done*2<samples:
            reason="过半模拟未结束或出错，不参与推荐"
        elif r["instant"]==samples:
            reason="全部样本都在这一步获胜"
        elif len(rows)==1:
            reason="当前唯一合法行动"
        elif r is first and len(eligible)>1 and r["wins"]==eligible[1]["wins"]:
            if r["completed"]>eligible[1]["completed"]:
                reason="胜场相同，完成的模拟更多"
            elif r["draws"]>eligible[1]["draws"]:
                reason="胜场相同，平局更多"
            elif r["index"]==prior:
                reason="胜场并列，沿用内核建议"
            else:
                reason="胜场并列，按行动优先级选择"
        elif r is first:
            reason="相同模拟次数下胜场最多" if len(eligible)>1 else "唯一达到有效样本门槛"
        elif first and first["index"]==proof:
            reason="另有已复验的本回合斩杀"
        elif first and first["wins"]>r["wins"]:
            reason=f"相同预算下少赢 {first['wins']-r['wins']} 局"
        else:
            reason="胜场相同，暂未分出明显优势"
        r["reason"]=reason
    return dict(version=VERSION,mode=mode,side=side,samples=samples,
                best=first["index"] if first else None,rows=rows,verified=proof is not None)

def calculate(packet,state,mode,roster,target,remaining=None):
    require(mode in MODES and target in SAMPLE_TARGETS,"无效的胜率配置")
    legal=packet["legal"]
    require(not state["winner"] and 0<len(legal)<=512,"没有可分析的行动或候选超过预算")
    public=mode=="public"
    inputs=public_input(packet,state,roster,remaining) if public else dict(state=packet["state"])
    samples=min(target,max(1,(192 if target==12 else 768)//len(legal)))
    counts=offline.run(dict(inputs,forecast=samples,candidates=legal))
    rows=[]
    for i,(a,tally) in enumerate(zip(legal,counts,strict=True)):
        wins,losses,draws,limited,failed,instant,*delta=tally
        done=wins+losses+draws
        require(done+limited+failed==samples,"模拟计数不一致")
        opt=offline.describe(a,state,packet)
        rows.append(dict(index=i,type=opt["type"],label=distinct_label(opt,state,public),cost=opt["cost"],
                         effect=effects(delta,samples-failed,state["active"]),
                         wins=wins,losses=losses,draws=draws,completed=done,limited=limited,failed=failed,
                         instant=instant,rate=round(100*wins/done,1) if done else None))
    prior=None if public else packet.get("best")
    proof=prior if not public and (packet.get("search") or {}).get("win") else None
    return rank(rows,mode,state["active"],samples,proof,prior)

def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS forecasts(
        game TEXT,step INTEGER,mode TEXT,version TEXT,body TEXT,PRIMARY KEY(game,step,mode,version))""")
    db.execute("CREATE TABLE IF NOT EXISTS public_reports(receipt TEXT PRIMARY KEY)")

def read(db,key,n,mode):
    row=db.execute("SELECT body FROM forecasts WHERE game=? AND step=? AND mode=? AND version=?",
                   (key,n,mode,VERSION)).fetchone()
    return json.loads(row[0]) if row else None

def attach_demo(db,key,pack):
    path=Path(__file__).with_name("offline")/"demo-scores.z"
    if not path.is_file() or read(db,key,0,"full"):
        return
    reports=json.loads(zlib.decompress(path.read_bytes()))
    for n,pair in enumerate(reports):
        frame=pack["events"][n-1]["state"] if n else pack["initial"]
        if demo()[n]["frameHash"]!=digest(frame):
            break
        for mode,r in pair.items():
            if r["version"]==VERSION and mode==r["mode"]:
                db.execute("INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?)",(key,n,mode,VERSION,dump(r)))

def open_strategy_demo(lib):
    row=lib.db.execute("SELECT id FROM games WHERE kind='strategy-demo'").fetchone()
    if row:
        return row[0]
    path=Path(__file__).with_name("offline")/"strategy-demo.z"
    require(path.is_file(),"缺少随附的胜率对比示例")
    data=json.loads(zlib.decompress(path.read_bytes()))
    require(data["version"]==VERSION,"胜率对比示例需要更新")
    pack=data["pack"]
    key=lib.create(pack,"strategy-demo")
    for n,(packet,pair,event) in enumerate(zip(data["frames"],data["reports"],pack["events"],strict=True)):
        require(packet["legal"][event["playedIndex"]]["cmd"]["side"]==
                ("left" if event["side"]=="my" else "right"),"示例行动方不一致")
        offline.save(lib.db,key,n,packet)
        for mode,r in pair.items():
            lib.db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?)",(key,n,mode,VERSION,dump(r)))
    return key

def export_reports(db,key,pack):
    # Reports describe the state *before* the action at this index.
    for step,mode,body in db.execute("SELECT step,mode,body FROM forecasts WHERE game=? AND version=?",
                                     (key,VERSION)):
        if step<len(pack["events"]):
            event=pack["events"][step]
            report=json.loads(body)
            event.setdefault("forecasts",{})[mode]=report
            if mode=="public":
                db.execute("INSERT OR IGNORE INTO public_reports VALUES(?)",
                           (digest([event["beforeHash"],report]),))

def recorded(db,event,mode,side,source):
    # Imported evaluations are display-only. Never trust an imported model as a
    # source of hidden information or executable actions.
    if not isinstance(event.get("forecasts"),dict):
        return None
    data=event["forecasts"].get(mode)
    if not isinstance(data,dict) or data.get("mode")!=mode or data.get("side")!=side or data.get("version")!=VERSION:
        return None
    if mode=="public":
        receipt=digest([digest(source),data])
        if not db.execute("SELECT 1 FROM public_reports WHERE receipt=?",(receipt,)).fetchone():
            return None
        return dict(data,archived=True)
    rows=[]
    try:
        samples=data["samples"]
        require(type(samples) is int and 1<=samples<=48 and isinstance(data["rows"],list)
                and 1<=len(data["rows"])<=512,"样本无效")
        for item in data["rows"]:
            row={k:item[k] for k in ("index","label","type","cost","wins","losses","draws","limited","failed","instant")}
            require(all(type(row[k]) is int and 0<=row[k]<=10000 for k in row if k not in ("type","label")) and
                    all(isinstance(row[k],str) and len(row[k])<=300 for k in ("label","type")),"行动无效")
            done=row["wins"]+row["losses"]+row["draws"]
            require(done+row["limited"]+row["failed"]==samples and row["instant"]<=row["wins"],"计数无效")
            rows.append(dict(row,completed=done,rate=round(row["wins"]*100/done,1) if done else None,
                             effect=item["effect"][:150] if isinstance(item.get("effect"),str) else ""))
        require(sorted(r["index"] for r in rows)==list(range(len(rows))),"行动排序无效")
        return dict(rank(rows,mode,side,samples,prior=data.get("best")),archived=True,target=samples)
    except (TypeError,KeyError,ValueError):
        return None

def present(db,key,kind,n,pack,mode,view):
    if kind=="demo-replay":
        attach_demo(db,key,pack)
    state=view["state"]
    if state["winner"] or (mode=="public" and state["active"]!="my"):
        return
    event=pack["events"][n] if n<len(pack["events"]) else {}
    if kind in SUPPORTED:
        view["canForecast"]=True
        report=read(db,key,n,mode)
    else:
        source=pack["events"][n-1]["state"] if n else pack["initial"]
        report=recorded(db,event,mode,state["active"],source)
    if report:
        view["forecast"]=report
    if event and mode=="full":
        actual=event.get("playedIndex")
        if kind=="demo-replay" and n<len(demo()):
            actual=demo()[n]["actual"]
        if type(actual) is int:
            view["recordedAction"]=actual

def timeline(db,key,n,mode):
    points=[]
    # Only previous decisions, even in full mode. Never include the result of a future turn.
    for step,body in db.execute("""SELECT step,body FROM forecasts
        WHERE game=? AND mode=? AND version=? AND step<? ORDER BY step""",(key,mode,VERSION,n)):
        report=json.loads(body)
        if report["side"]=="my" and report["best"] is not None:
            top=next(r for r in report["rows"] if r["index"]==report["best"])
            if top["rate"] is not None:
                points.append(dict(cursor=step,rate=top["rate"],samples=top["completed"]))
    return points

def analyze(lib,a):
    from .library import state_at
    target=a.get("samples",12)
    require(type(target) is int and target in SAMPLE_TARGETS,"请选择支持的模拟预算")
    def check():
        key,kind,n,pack,rev,mode=lib.current()
        require(key==a.get("id") and n==a.get("cursor") and rev==a.get("rev") and mode==a.get("mode"),
                "局面或视角已改变，放弃旧分析")
        return key,kind,n,pack,mode
    # Never hold the database lock while simulating. A takeover or seek works
    # immediately, and a stale result cannot overwrite the new decision.
    with lib.forecast_lock:
        with lib.lock:
            key,kind,n,pack,mode=check()
            state=state_at(pack,n)
            require(kind in SUPPORTED and not state.get("winner"),"没有可信的对战检查点")
            require(mode=="full" or state["active"]=="my","不透明视角仅分析己方决策")
            saved=read(lib.db,key,n,mode)
            if saved and saved["target"]>=target:
                return saved
            if kind!="demo-replay":
                packet=offline.load(lib.db,key,n)
                initial=offline.load(lib.db,key,0)
            else:
                require(n<len(demo()) and demo()[n]["frameHash"]==digest(state),"示例与分析检查点不一致")
                packet,initial=demo()[n],demo()[0]
            roster=initial.get("roster",[])
            if not roster and pack.get("match",{}).get("queue","training")=="training":
                roster=offline.deck(state["my"]["nation"])
        if mode=="public" and kind=="local":
            from .draws import ledger
            remaining,_=ledger(pack,n,state,True)
            report=calculate(packet,state,mode,roster,target,list(remaining.values()))
        else:
            report=calculate(packet,state,mode,roster,target)
        report["target"]=target
        with lib.lock,lib.db:
            check()
            lib.db.execute("INSERT OR REPLACE INTO forecasts VALUES(?,?,?,?,?)",(key,n,mode,VERSION,dump(report)))
        return report
