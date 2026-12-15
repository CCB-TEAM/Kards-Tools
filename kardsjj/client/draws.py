"""Public view of the viewer's unordered remaining construction, never the next card."""
from collections import Counter

from .offline import catalog

ZONES={"deck":"牌库","hand":"手牌","support":"支援线","front":"前线","discard":"弃牌","removed":"移出"}


def derived(value):
    return type(value) is int and 0<value<100000


def changes(moves,viewer,row=None):
    """Use only sanitized transition summaries. Unknown identities stay anonymous."""
    if not isinstance(moves,list):
        return []
    result=[]
    for item in moves[:1000]:
        if not isinstance(item,dict) or item.get("side") not in ("left","right"):
            continue
        src,dest=item.get("from"),item.get("to")
        if not isinstance(dest,str) or dest not in ZONES or (src is not None and (not isinstance(src,str) or src not in ZONES)):
            continue
        mine=item["side"]==viewer
        if not mine and dest not in ("support","front"):
            continue
        ident=item.get("derived")
        extra="衍生 #"+str(ident)+" " if derived(ident) else ""
        key=item.get("key")
        c=catalog().get(key) if isinstance(key,str) else None
        name=(c["title_zh"] or c["title"]) if c else "未知卡牌"
        if item.get("created") and extra:
            text="生成至"+ZONES[dest]
        elif src and dest=="deck":
            text=ZONES[src]+" → 洗回牌库"
        elif src=="deck" and dest=="hand":
            text="牌库 → 抽入手牌"
        elif src:
            text=ZONES[src]+" → "+ZONES[dest]
        else:
            continue
        result.append(("我方" if mine else "对方")+" · "+extra+name+" · "+text)
        if extra and row is not None:
            row.setdefault("traces",{})[extra.strip()]=result[-1]
    return result


def show(state, pool, viewer):
    if not isinstance(pool,dict) or pool.get("viewer")!=viewer:
        return
    raw=pool.get("counts")
    total=state["counts"]["my"].get("deck",0)
    if not isinstance(raw,dict) or not total or len(raw)>total:
        return
    if any(type(n) is not int or n<1 for n in raw.values()) or sum(raw.values())>total:
        return
    cards=catalog()
    known=Counter()
    costs={}
    rows=[]
    for key,n in raw.items():
        c=cards.get(key)
        if not c or not (c.get("title_zh") or c.get("title")):
            continue
        name=c["title_zh"] or c["title"]
        role=c["kind"]
        kind="order" if role in ("event","order") else "counter" if role in ("counter","countermeasure") else "unit"
        known[name]+=n
        costs[name]=c["cost"]
        # A catalog preview, not an in-game instance. The key and order are independent of deck order.
        face=dict(id="odds-"+key,key=key,catalogId=c["official_id"],name=name,kind=kind,role=role,
                  cost=c["cost"],attack=c.get("attack",0),defense=c.get("defense",0),op=c.get("operation_cost",0),
                  zone="deck",side="my",owner="my",moves=0,attacks=0,slot=0,tags=[],known=True,armed=False)
        rows.append(dict(card=face,count=n))
    extras=pool.get("extras")
    if isinstance(extras,list) and len(extras)<=total:
        by_key={r["card"]["key"]:r["card"] for r in rows}
        derived_cards=[]
        for item in extras:
            if not isinstance(item,dict) or not derived(item.get("derived")):
                continue
            key=item.get("key")
            if isinstance(key,str) and key in by_key:
                ref=str(item["derived"])
                derived_cards.append(dict(by_key[key],id="extra-"+ref,extra=True,origin="衍生 #"+ref))
        if derived_cards:
            state["deckExtras"]=derived_cards
    if rows:
        state["drawCards"]=sorted(rows,key=lambda r:(r["card"]["cost"],r["card"]["key"]))
        state["untracked"]=total-sum(known.values())
        if not state["untracked"]:
            state["knownDeck"]=dict(sorted(known.items()))
            state["knownCosts"]=dict(sorted(costs.items()))


def ledger(pack,n,state,public,rows=None):
    """Rebuild at the cursor from trusted local frames, not future disclosures."""
    initial={c["id"]:c for c in pack["initial"]["cards"]}
    known={i:c["key"] for i,c in initial.items() if c["side"]=="my" and c["zone"] in ("deck","hand")}
    labels={}
    prev=initial
    for step,event in enumerate(pack["events"][:n]):
        now={c["id"]:c for c in event["state"]["cards"]}
        moves=[]
        for i,c in now.items():
            mine=c["side"]=="my"
            dest=c["zone"]
            if not mine and (dest not in ("support","front") or (public and not c["known"])):
                continue
            src=prev.get(i,{}).get("zone")
            if not public or dest in ("hand","front","support","discard"):
                known[i]=c["key"]
            tag=labels.setdefault(i,len(labels)+1) if i not in initial else None
            if rows is None or src==dest or (not tag and dest!="deck" and src not in ("deck","discard")):
                continue
            moves.append({"side":"left" if mine else "right","key":c["key"] if known.get(i)==c["key"] else None,
                          "from":src,"to":dest,"derived":tag,"created":i not in prev})
        if rows is not None:
            row=rows[step]
            row["changes"].extend(changes(moves,"left",row))
        prev=now
    remaining={c["id"]:known[c["id"]] for c in state["cards"] if c["side"]=="my" and c["zone"]=="deck"
               and known.get(c["id"])==c["key"]}
    return remaining,labels


def local(view,pack,n,state,public):
    remaining,labels=ledger(pack,n,state,public,view["rows"])
    selected=view["state"]
    visible={(c["side"],c["zone"],c["slot"]):c for c in selected["cards"] if c["side"]=="my"}
    counts=Counter(remaining.values())
    extras=[]
    for c in state["cards"]:
        if c["side"]!="my":
            continue
        tag=labels.get(c["id"])
        if public and c["zone"]=="deck":
            if c["id"] in remaining and tag:
                extras.append(dict(key=remaining[c["id"]],derived=tag))
        elif tag and c["zone"]!="removed":
            face=visible.get(("my",c["zone"],c["slot"]))
            if face:
                face.update(extra=True,origin="衍生 #"+str(tag))
    if public:
        show(selected,dict(viewer="my",counts=counts,extras=extras),"my")
