"""Validate supplied observations, project visible information and compute deltas.
The log is evidence of recorded states. It does not certify game rules.
"""
from collections import Counter
import hashlib
import json

SIDES = ("my", "enemy")
SIDE = {"my":"我方","enemy":"对方"}
ZONES = {"deck":"牌库","hand":"手牌","support":"支援","front":"前线","discard":"弃牌","removed":"移出"}
ACTIONS = {"draw":"抽到","deploy":"部署","return":"回手","move":"移动","attack":"攻击",
           "turn":"回合开始","end":"回合结束","order":"使用指令","counter":"反制","discard":"弃置",
           "control":"控制权变化","transform":"变形","create":"生成","copy":"复制","mulligan":"换牌",
           "shuffle":"洗牌","reveal":"公开","win":"对局结束","change":"状态更新",
           "hand_target":"选择手牌","select":"选择"}

def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",",":"), sort_keys=True, allow_nan=False)

def digest(state):
    return hashlib.sha256(dump(state).encode()).hexdigest()

def require(valid, detail):
    if not valid:
        raise ValueError(detail)

def label(x):
    return isinstance(x,str) and 0<len(x)<=300

def validate(s, prev=None):
    require(isinstance(s,dict) and type(s.get("turn")) is int and s["turn"]>=0 and s.get("active") in SIDES,"缺少回合或行动方")
    require(s.get("winner") in (*SIDES,"draw",None), "无法识别胜负")
    for side in SIDES:
        p=s.get(side)
        require(isinstance(p,dict) and all(type(p.get(k)) is int or (s.get("incomplete") and p.get(k) is None)
                for k in ("hq","limit","credits")), "总部或费用数据不完整")
        require(all(label(p.get(k)) for k in ("name","nation")), "玩家或阵营无效")
    require(isinstance(s.get("cards"),list) and len(s["cards"])<=1000,"卡牌列表无效")
    ids, positions = {}, set()
    for c in s["cards"]:
        require(isinstance(c,dict) and all(label(c.get(k)) for k in ("id","name","key")), "卡牌缺少实例编号或名称")
        require(c["id"] not in ids, "卡牌实例编号重复")
        require(c.get("side") in SIDES and c.get("owner") in SIDES and label(c.get("zone")) and c["zone"] in ZONES, "牌区或归属无效")
        require(c.get("kind") in ("unit","order","counter","unknown"), "卡牌类型无效")
        require(all(type(c.get(k)) is int for k in ("slot","cost","op","attack","defense","moves","attacks")), "卡牌数值无效")
        require(isinstance(c.get("tags"),list) and all(label(t) for t in c["tags"]) and
                type(c.get("known")) is bool and type(c.get("armed")) is bool,"卡牌状态无效")
        pos=c["side"],c["zone"],c["slot"]
        require(c["slot"]>=0 and pos not in positions, "同一位置出现多张牌")
        ids[c["id"]]=c["owner"]
        positions.add(pos)
    require(all(slot==0 or (side,zone,slot-1) in positions for side,zone,slot in positions),"牌区位置必须从 0 连续编号")
    for side in SIDES:
        hq=s[side].get("hqSlot")
        require(hq is None or type(hq) is int and 0<=hq<=sum(a==side and z=="support" for a,z,_ in positions),
                "总部位置超出支援阵线")
    pool=s["my"].get("knownDeck")
    if pool is not None:
        require(isinstance(pool,dict) and all(label(k) and type(v) is int and v>0 for k,v in pool.items())
                and sum(pool.values())==sum(c["side"]=="my" and c["zone"]=="deck" for c in s["cards"]),
                "我方已知牌池数量无效")
    if prev:
        require(not prev.get("winner"),"胜负已定，不能继续写入动作")
        require(s["turn"]>=prev["turn"], "回合倒退")
        for c in prev["cards"]:
            require(ids.get(c["id"])==c["owner"], "实例缺失或原归属变化，移出请保留 removed 记录")

def parse_event(e, prev, index, last=None):
    require(isinstance(e,dict) and label(e.get("id")) and e.get("type")=="frame", "无法处理该动作或缺少事件编号")
    require(e.get("side") in SIDES and label(e.get("label")), "动作方或描述缺失")
    require(type(e.get("seq",index)) is int and e.get("seq",index)==index,"动作序号不连续")
    require(label(e.get("action","change")), "动作类型无效")
    require(isinstance(e.get("played",[]),list) and all(label(k) for k in e.get("played",[])),
            "已用牌编号列表无效")
    s=e.get("state")
    if prev.get("winner") and e.get("action")=="win" and (not last or last.get("action")!="win"):
        require(not e.get("played"),"终局标记不能重复记入已用牌")
        require(dump(s)==dump(prev),"终局标记与胜负状态不一致")
    else:
        validate(s,prev)
    require(set(e.get("played",[]))<={c["id"] for c in s["cards"]},"已用牌实例不存在")
    if e.get("card") is not None:
        require(any(c["id"]==e["card"] for c in s["cards"]), "动作中的卡牌实例不存在")
    if "beforeHash" in e:
        require(e["beforeHash"]==digest(prev), "与动作前局面不一致")
    if "afterHash" in e:
        require(e["afterHash"]==digest(s), "与动作后局面不一致")
    return e

def normalize(data):
    require(isinstance(data,dict),"请选择对局 JSON 文件")
    error=None
    if data.get("format")=="kardstool-frames/1":
        from .sources import convert, ImportIssue
        try:
            data=convert(data)
        except ImportIssue as exc:
            if not exc.partial:
                raise
            data=exc.partial
            error={"index":exc.index,"message":str(exc)}
    require(type(data.get("version")) is int and data["version"]==1 and isinstance(data.get("events"),list) and label(data.get("title")),
            "仅支持 V1 局面记录、KardsTool 结构化记录或 .kardsreplay，摘要日志缺少逐步数据")
    require(len(data["events"])<=5000,"对局步骤过多")
    validate(data.get("initial"))
    out={k:str(data.get(k,"未知"))[:180] for k in ("title","source","build")}
    out.update(version=1,initial=data["initial"],events=[])
    match=data.get("match")
    if isinstance(match,dict) and match.get("queue") in ("training","ranked","casual","classic"):
        out["match"]={k:match[k][:100] for k in ("queue","started","deck","ai","client","ally")
                      if isinstance(match.get(k),str)}
        if type(match.get("revision")) is int:
            out["match"]["revision"]=match["revision"]
    prev=data["initial"]
    seen={}
    for e in data["events"]:
        try:
            if isinstance(e,dict) and label(e.get("id")) and e["id"] in seen:
                require(dump(e)==dump(seen[e["id"]]), "同一动作编号的内容冲突")
                continue
            parse_event(e,prev,len(out["events"])+1,out["events"][-1] if out["events"] else None)
            seen[e["id"]]=e
            out["events"].append(e)
            prev=e["state"]
        except (TypeError, ValueError, KeyError) as exc:
            error={"index":len(out["events"])+1,"message":str(exc)}
            break
    issue=error or data.get("issue")
    if issue:
        require(isinstance(issue,dict), "中断记录无效")
        out["issue"]={"index":len(out["events"])+1,"message":str(issue.get("message","记录中断"))[:200]}
    return out

def project(s, public, names):
    # Aliases are issued only when an instance first becomes visible. A private
    # deck slot or an internal ID must never encode which card will be drawn.
    cards=[]
    counts={side:Counter() for side in SIDES}
    for c in s["cards"]:
        side,zone=c["side"],c["zone"]
        counts[side][zone]+=1
        if public:
            if zone=="deck" or (side=="enemy" and not c["known"]):
                names.pop(c["id"],None)
                counts[side]["hidden_"+zone]+=1
                continue
            visible={k:c[k] for k in ("id","name","key","owner","side","zone","kind","slot","cost","op","attack","defense","moves","attacks","tags","known","armed","catalogId") if k in c}
            for field, allowed in (("effectType", (0, 9, 13)), ("armor", (0, 1, 2, 3))):
                if type(c.get(field)) is int and c[field] in allowed:
                    visible[field]=c[field]
            c=visible
            if c["id"] not in names:
                names[0]=names.get(0,0)+1
                names[c["id"]]="v"+str(names[0])
            c["id"]=names[c["id"]]
            if side=="enemy" and zone=="hand":
                c["armed"]=False
                c["slot"]=sum(card["side"]==side and card["zone"]==zone for card in cards)
        cards.append(c)
    out={k:s.get(k) for k in ("turn","active","winner","incomplete","analysisReady")}
    for side in SIDES:
        p=s[side]
        out[side]={k:p.get(k) for k in ("name","nation","hq","credits","limit","hqSlot")}
        if label(p.get("hqName")):
            out[side]["hqName"]=p["hqName"]
        counts[side]["armed"]=None if public and side=="enemy" else sum(c["armed"] for c in cards if c["side"]==side)
    out.update(cards=cards,counts=counts)
    if s["my"].get("knownDeck"):
        out["knownDeck"]=s["my"]["knownDeck"]
        if public:
            from .samples import catalog
            # Only the independently disclosed names are used as input here.
            out["knownCosts"]={r["name"]:r["cost"] for r in catalog().values()
                               if r["name"] in out["knownDeck"] and type(r["cost"]) is int}
    front={c["side"] for c in cards if c["zone"]=="front"}
    out["front"]=next(iter(front)) if len(front)==1 else s.get("frontlineOwner")
    return out

def place(board,c):
    hq=board[c["side"]].get("hqSlot")
    return c["slot"]+1+int(c["zone"]=="support" and hq is not None and c["slot"]>=hq)

def history_images(old, new, last, focus, target):
    """Use only projected frames. Do not look up an earlier picture in today's deck."""
    actor=None
    affected=[]
    for card in new["cards"]:
        key=card["id"]
        before=last.get(key)
        source=key==focus
        if not source and key!=target:
            if before is None or not any(before[k]!=card[k] for k in
                    ("side","zone","key","defense","attack","tags","cost","op","armed")):
                continue   # Shifting neighbours and spent actions aren't targets.
        face=before if before and source else card
        image={k:face[k] for k in ("name","kind","key","catalogId","side") if k in face}
        if before and before["kind"]=="unit":
            image["amount"]=card["defense"]-before["defense"]
            if before["zone"] in ("front","support") and card["zone"]=="discard":
                image["destroyed"]=True
        if source:
            actor=image
        else:
            affected.append(image)
    for side in SIDES:
        a,b=old[side]["hq"],new[side]["hq"]
        if a!=b and None not in (a,b):
            affected.append(dict(kind="hq",key="",name=SIDE[side]+"总部",side=side,
                                 amount=b-a,hq=b,nation=new[side]["nation"],hqName=new[side].get("hqName")))
    return dict(actor=actor,affected=affected)

def delta(old, new, e, public, names):
    last={c["id"]:c for c in old["cards"]}
    ids=[]
    changes=[]
    played=[]
    detected=None
    action=e.get("action")
    for side in SIDES:
        before,after=old[side]["hqSlot"],new[side]["hqSlot"]
        if before!=after and None not in (before,after):
            changes.append(f"{SIDE[side]}总部位置 {before+1} → {after+1}")
        for k,tag in (("hq","总部"),("credits","费用"),("limit","上限")):
            a,b=old[side][k],new[side][k]
            if a!=b:
                changes.append(f"{SIDE[side]}{tag} {a} → {b}")
        for z in ("hand","deck"):
            a,b=old["counts"][side][z],new["counts"][side][z]
            if a!=b:
                changes.append(f"{SIDE[side]}{ZONES[z]} {a} → {b}")
                if z=="deck" and b<a:
                    detected="draw"
    focus=names.get(e.get("card")) if public else e.get("card")
    played_ids={names.get(k) if public else k for k in e.get("played",[])}
    for c in new["cards"]:
        cid=c["id"]
        p=last.get(cid)
        info=[]
        if not p:
            info.append("出现于"+ZONES[c["zone"]])
        else:
            if p["zone"]!=c["zone"]:
                info.append(ZONES[p["zone"]]+" → "+ZONES[c["zone"]])
                if c["zone"]=="hand":
                    detected="draw" if p["zone"]=="deck" else "return"
            elif place(old,p)!=place(new,c) and (action in ("shuffle","reorder") or c["zone"] in ("support","front")):
                info.append(f"{ZONES[c['zone']]}位置 {place(old,p)} → {place(new,c)}")
            if p["side"]!=c["side"]:
                info.append("控制方变为"+SIDE[c["side"]])
            if p["key"]!=c["key"]:
                info.append("由"+p["name"]+"变形")
            for k,name in (("attack","攻击"),("defense","防御"),("cost","费用"),("op","行动费"),
                           ("moves","移动"),("attacks","可攻"),("armed","反制"),("tags","状态")):
                if c[k]!=p[k]:
                    info.append(f"{name} {p[k]} → {c[k]}")
        if info:
            ids.append(cid)
            changes.append(c["name"]+" · "+"，".join(info))
        if (cid in played_ids or ("played" not in e and
                ((p and p["zone"]=="hand" and c["zone"] in ("support","front")) or
                 (not p and public and c["zone"] in ("support","front") and action=="deploy" and focus==cid) or
                 (c["zone"]=="discard" and action in ("order","counter","play") and focus==cid)))):
            played.append(c)
    if focus and focus not in ids:
        ids.append(focus)
    if public:
        # Do not reuse free-text labels with private targets or draw details.
        short=ACTIONS.get(action,ACTIONS.get(detected,"局面更新"))
        title=short+next((" "+c["name"] for c in new["cards"] if c["id"]==focus),"")
    else:
        title=e["label"]
        if e.get("driver") in ("托管","自训策略","采纳建议","手动","复验","对手"):
            changes.insert(0,("接管 · " if e.get("takeover") is True else "操作 · ")+e["driver"])
        choice=e.get("decision")
        suggestion=e.get("suggestion")
        if suggestion!=choice and isinstance(suggestion,dict) and label(suggestion.get("label")):
            changes.append("当时 AI 建议 · "+suggestion["label"])
        if isinstance(choice,dict) and isinstance(choice.get("candidates"),list) and choice["candidates"]:
            changes.append("候选 · "+" / ".join(x for x in choice["candidates"] if isinstance(x,str)))
        if isinstance(e.get("generated"),list) and e["generated"]:
            changes.append("本步生成 · "+"、".join(c["name"] for c in new["cards"] if c["id"] in e["generated"]))
        if isinstance(e.get("random"),list) and e["random"]:
            changes.append(f"随机结算 · {len(e['random'])} 条记录")
            for trace in e["random"][:16]:
                if not isinstance(trace,dict):
                    continue
                if trace.get("kind")=="target" and type(trace.get("resolved")) is int:
                    uid=str(trace["resolved"])
                    name=next((c["name"] for c in new["cards"] if c["id"]==uid),None)
                    if name:
                        changes.append("随机目标 · "+name)
                elif trace.get("kind")=="card_index" and type(trace.get("index")) is int and type(trace.get("count")) is int:
                    changes.append(f"随机抽选 · {trace['count']} 项中第 {trace['index']+1} 项")
    target=e.get("decision",{}).get("target") if isinstance(e.get("decision"),dict) else None
    if action=="attack":
        target=target or e.get("target")
        if not target:
            target=next(("hq" for k in SIDES if old[k]["hq"]!=new[k]["hq"]),None)
        if public and target!="hq":
            target=names.get(target) if isinstance(target,str) else None
    else:
        target=None
    safe=action if action in ACTIONS else "change"
    if public and not focus and safe not in ("turn","end","draw","win","shuffle","mulligan"):
        safe=detected or "change"
    return dict(label=title,turn=new["turn"],side=e["side"],ids=ids,changes=changes,played=played,
                action=safe,card=focus,target=target,
                **history_images(old,new,last,focus,target))

def display(pack, cursor, public=False):
    names={}
    current=project(pack["initial"],public,names)
    rows=[]
    played=[]
    for i,e in enumerate(pack["events"],1):
        if i>cursor and public:
            rows.append(dict(label="尚未播放",ids=[],changes=[],turn=None,side=None))
            continue
        nxt=project(e["state"],public,names)
        row=delta(current,nxt,e,public,names)
        for c in row.pop("played"):
            if i<=cursor:
                played.append(dict(c,step=i))
        rows.append(row)
        if i==cursor:
            selected=nxt
        current=nxt
    if not cursor:
        selected=project(pack["initial"],public,{})
    issue=pack.get("issue")
    if issue and public:
        issue=dict(index=issue["index"],message="记录不一致，已停在上一处可验证局面")
    # Only mark observable instances. Never expose an initial deck ID or a concealed origin.
    starting={c["id"] for c in pack["initial"]["cards"]}
    extra={c["id"] for c in (pack["events"][cursor-1]["state"] if cursor else pack["initial"])["cards"]
           if c["side"]=="my" and (c["id"] not in starting or c.get("origin") or c["owner"]!="my" or c.get("extra") is True)}
    if public:
        extra={names.get(cid) for cid in extra}
    selected["cards"]=[dict(c,extra=True) if c["id"] in extra else c for c in selected["cards"]]
    return dict(title=pack["title"],source=pack["source"],build=pack["build"],state=selected,
                cursor=cursor,rows=rows,played=played,issue=issue,mode="public" if public else "full")
