"""Small scripted feeds for the local display. No game process or login."""
from pathlib import Path
from collections import Counter
from copy import deepcopy
from functools import cache
import json

ROOT = Path(__file__).resolve().parent
UI = ROOT.parent / "replay-ui"
DECK = {
    "my": "raf_buffalo_mk_i dilemma 2_pounder seaforth_highlanders valentine_mk_iii vildebeest interception 17_pounder blenheim_mk_i the_biscuit_boys p40_kittyhawk cromwell_mk_iv".split(),
    "enemy": "wespe tactical_retreat heinkel_he_111 rapid_engagement panzer_iiij 304_panzergrenadier pak_38 fw_190_f9 fieseler_fi_156 33_panzergrenadier retaliation panzer_iiih".split(),
}

@cache
def catalog():
    return {c["cardId"]: c for c in json.loads((UI / "src/domain/official-cards.data.json").read_text("utf-8-sig"))}

def unit(side, num, key):
    d = catalog()[key]
    role = d["type"]
    return dict(id=side + "-" + str(num + 1), key=key, name=d["name"], side=side, owner=side,
                zone="hand" if num < 4 else "deck", slot=num if num < 4 else num-4,
                kind={"order":"order","countermeasure":"counter"}.get(role,"unit"),
                role=role if role != "infantry" else "ground", cost=d["cost"],
                op=d.get("operationCost") or 0, attack=d.get("attack") or 0, defense=d.get("defense") or 0,
                tags=d.get("attributes") or [], moves=0, attacks=0, armed=False, known=False)

def panel():
    initial = dict(turn=5, active="my", winner=None,
                   my=dict(name="我方",nation="英国",hq=18,credits=5,limit=5,hqSlot=0),
                   enemy=dict(name="对方",nation="德国",hq=17,credits=0,limit=4,hqSlot=0),
                   cards=[unit(side,i,key) for side,keys in DECK.items() for i,key in enumerate(keys*2)])
    events = []
    # The local player has an independently disclosed deck list. Only
    # multiplicities and observed own draws feed the public estimate.
    initial["my"]["knownDeck"]=dict(Counter(catalog()[k]["name"] for k in (DECK["my"]*2)[4:]))
    s = deepcopy(initial)
    for side in DECK:
        c = next(c for c in s["cards"] if c["side"] == side and c["zone"]=="deck" and c["slot"]==0)
        if side=="enemy":
            s["active"]="enemy"
            s["enemy"].update(credits=5,limit=5)
            events.append(dict(id="turn-5b",side=side,type="frame",action="turn",label="对方回合开始",state=deepcopy(s)))
        c.update(zone="hand",slot=4)
        if side=="my":
            s["my"]["knownDeck"][c["name"]]-=1
        for other in s["cards"]:
            if other["side"]==side and other["zone"]=="deck":
                other["slot"]-=1
        events.append(dict(id=side+"-draw",side=side,type="frame",action="draw",card=c["id"],
                           label="抽到 "+c["name"],state=deepcopy(s)))
        s[side]["credits"]-=c["cost"]
        c.update(zone="support",slot=0,known=True)
        events.append(dict(id=side+"-deploy",side=side,type="frame",action="deploy",card=c["id"],
                           label="部署 "+c["name"],state=deepcopy(s)))
    return dict(version=1,title="双向记牌测试局",source="demo",build="本地卡表 · 构造事件",initial=initial,events=events)

def return_event():
    s = panel()["events"][-1]["state"]
    c = next(c for c in s["cards"] if c["id"]=="my-5")
    c.update(zone="hand",slot=4)
    return dict(id="live-return-1",side="my",type="frame",action="return",card=c["id"],
                label="回手 "+c["name"],state=s)

def table():
    """Playable decision point with a recorded line, no account or online source."""
    from .analysis import options
    from .library import simulated
    cards=[]
    def place(side,zone,keys):
        for slot,key in enumerate(keys.split()):
            card=unit(side,len(cards),key)
            ready=side=="my" and zone in ("support","front")
            card.update(zone=zone,slot=slot,known=zone in ("front","support"),
                        moves=int(ready and zone=="support"),
                        attacks=(2 if "fury" in card["tags"] else 1) if ready else 0)
            cards.append(card)
    place("my","support","valentine_mk_iii east_surrey_regiment")
    place("my","front","lancashire_fusiliers")
    place("enemy","support","1_infantry_regiment panzer_ivg")
    place("my","hand","hurricane_mk_i 5th_brigade humber_mk_ii spitfire_mk_ia")
    place("enemy","hand","me_bf_109_e jagdpanther henschel_hs_123 panzer_iiij")
    place("my","deck","5th_brigade swordfish_mk_i 25_pounder gladiator_mk_i humber_mk_ii 25_pounder blenheim_mk_iv 5th_brigade swordfish_mk_i hurricane_mk_i")
    place("enemy","deck","panzer_iia panzer_iiij junkers_ju_88_a 8_fallschirmjger 1_infantry_regiment 980_volksgrenadier me_bf_109_e panzer_iia")
    known=dict(Counter(c["name"] for c in cards if c["zone"]=="deck" and c["side"]=="my"))
    initial=dict(turn=7,active="my",winner=None,analysisReady=True,analysisHandCounts={"my":4,"enemy":4},
                 my=dict(name="我方",nation="英国",hq=14,hqSlot=1,credits=6,limit=7,knownDeck=known),
                 enemy=dict(name="对方",nation="德国",hq=7,hqSlot=1,credits=1,limit=6),cards=cards)
    events=[]
    s=initial
    for kind,key,target in [("deploy","5th_brigade",None),("move","valentine_mk_iii",None),
                            ("attack","lancashire_fusiliers","enemy-4"),("attack","valentine_mk_iii","hq"),
                            ("attack","valentine_mk_iii","hq")]:
        cid=next(c["id"] for c in s["cards"] if c["key"]==key and c["zone"]!="deck")
        action=next(a for a in options(s) if a["type"]==kind and a["card"]==cid and a.get("target")==target
                    and (kind!="deploy" or a.get("beforeHq")))
        e=simulated(s,action)
        e["id"]="table-"+str(len(events)+1)
        s=e["state"]
        events.append(e)
    return dict(version=1,title="前线推演 · 英德",source="demo",build="基础规则 · 构造局",initial=initial,events=events)

def example(key):
    if key=="table":
        return table()
    if key=="panel":
        return panel()
    file = {"klink":"klink/example.json","opening":"sources/kardstool-demo.json",
            "lethal":"analysis/example.json","match":"fixtures/match.json","attack":"klink/attack.json"}.get(key)
    if not file or not (ROOT/file).is_file():
        raise ValueError("此样例尚未就绪")
    return json.loads((ROOT/file).read_text("utf-8-sig"))
