"""Bounded independent state transitions for ordinary current unit profiles.

The only public inputs are a start, named static definitions and a prefix. Every
step returns a new state. A rejected action leaves its input and result equal.
"""
from copy import deepcopy
from ..bytecode import require

SIDES = (1,2)
BOARD = (5,6,7)
HQ = {1:1,2:41}
KINDS = {"tank","artillery","infantry","fighter","bomber"}
TRAITS = {"Blitz","Shock","Fury","Guard","Ambush"}
RECORD = {"play":["XActionPlayCardFromHand"], "move":["XActionMoveCardToLine"],
          "attack":["XActionAttackCard"], "end":["XActionEndOfTurn","XActionStartOfTurn"]}


def number(n, lo=0, hi=1000):
    require(type(n) is int and lo <= n <= hi, "invalid_integer")
    return n


def row(state, zone):
    return sorted((c for c in state["units"] if c["zone"]==zone),key=lambda c:(c["slot"],c["id"]))


def ordered(state):
    for key,start in (("hands",3),("decks",1)):
        state[key] = [[c["id"] for c in row(state,z)] for z in (start,start+1)]
    return state


def step(op, actor=0, target=0):
    require(type(op) is str and op in RECORD and (op == "end") == (number(actor,0,80)==0)
            and (op == "attack") == (number(target,0,80)!=0), "invalid_command")
    return dict(op=op,actor=actor,target=target)


def default_start(turn=7, active=1, seed=27198077):
    return dict(turn=turn, active=active, seed=seed, hq=[20,20], credits=[10,10],
                slots=[10,10], units=[])


def add(start,key,side,zone,*,wound=0):
    require(side in SIDES and zone in (side,side+2,side+4,7), "wrong_starting_side")
    entities = start["units"]
    uid = HQ[side]+1+sum(c["side"]==side for c in entities)
    require(uid <= 40*side, "too_many_instances")
    slot = sum(c["zone"]==zone for c in entities) + int(zone in (5,6))
    entities.append(dict(id=uid,key=key,side=side,zone=zone,slot=slot,wound=wound))
    return uid


def _quota(words):
    return 2 if "Fury" in words else 1


def validate_profiles(profiles):
    require(profiles, "empty_profiles")
    for key,p in profiles.items():
        face = p["stats"]
        require(set(p)=={"id","stats","keywords","innate_abilities","heavy_armor","cipher","target_tax","effect_type"}
                and p["effect_type"]==0 and p["id"]==key and isinstance(key,str) and key.startswith("card_unit_")
                and face["kind"] in KINDS and number(face["range"],1,2)
                and not p["innate_abilities"] and not p["target_tax"] and not p["cipher"]
                and not p["heavy_armor"] and set(p["keywords"])<=TRAITS
                and sorted(set(p["keywords"])) == p["keywords"], "unconfirmed_profile")
        for name in ("attack","defense","cost","operation_cost"):
            number(face[name],int(name in ("defense","attack")),24)


def initialize(start, profiles):
    require(set(start) == {"turn","active","seed","hq","credits","slots","units"}
            and type(start["units"]) is list and len(start["units"])<=78, "invalid_start")
    require(all(isinstance(start[k],list) and len(start[k])==2 for k in ("hq","credits","slots")),
            "missing_side")
    for i in range(2):
        number(start["hq"][i],1,20)
        number(start["credits"][i],0,number(start["slots"][i],0,12))
    state = dict(turn=number(start["turn"],1,500),active=number(start["active"],1,2),
                 seed=number(start["seed"],0,2**64-1)&0xffffffff,front=0,spent=0,fatigue=[0,0],
                 ended=False,winner=0,cursor=0,units=[],hq=list(start["hq"]),slots=list(start["slots"]),
                 credits=list(start["credits"]))
    used = set()
    for c in sorted(start["units"],key=lambda c:c["id"]):
        require(set(c)=={"id","key","side","zone","slot","wound"} and c["key"] in profiles,
                "unrecognized_template")
        side,z = number(c["side"],1,2),number(c["zone"],1,7)
        uid = number(c["id"],HQ[side]+1,40*side)
        require(uid not in used and z in (side,side+2,side+4,7), "invalid_instance")
        used.add(uid)
        if z==7:
            require(state["front"] in (0,side), "opposing_frontlines")
            state["front"] = side
        p = profiles[c["key"]]
        f = p["stats"]
        hp = f["defense"]
        damage = number(c["wound"],0,hp-1 if z in BOARD else 0)
        state["units"].append(dict(id=uid,key=c["key"],side=side,zone=z,slot=number(c["slot"],0,39),
             attack=f["attack"], defense=hp-damage, entered=start["turn"]-1 if z in BOARD else -1,
             moved=False,strikes=0,left=_quota(p["keywords"]),hit=False,words=list(p["keywords"])))
    for z,limit in enumerate((0,39,39,9,9,4,4,5)):
        chosen = row(state,z)
        base = int(z in (5,6))
        require(len(chosen)<=limit and [c["slot"] for c in chosen]==list(range(base,len(chosen)+base)),
                "wrong_slot_or_capacity")
    return ordered(state)


def _unit(state,uid):
    return next((c for c in state["units"] if c["id"]==uid),None)


def _target(state,uid):
    if uid in (1,41):
        side = 1 if uid==1 else 2
        return dict(id=uid,side=side,zone=side+4,slot=0,words=[],attack=0,defense=state["hq"][side-1])
    return _unit(state,uid)


def _guarded(state,target):
    return "Guard" not in target["words"] and any(abs(item["slot"]-target["slot"])==1
             and "Guard" in item["words"] and item["side"]==target["side"] for item in row(state,target["zone"]))


def _reason(state,profiles,action):
    if state["ended"]:
        return "finished"
    kind = action["op"]
    if kind == "end":
        return ""
    unit = _unit(state,action["actor"])
    if not unit or unit["side"] != state["active"]:
        return "wrong_owner"
    side = unit["side"]
    face = profiles[unit["key"]]["stats"]
    funds = state["credits"][side-1]
    if kind=="play":
        if unit["zone"] != side+2:
            return "not_in_hand"
        if funds < face["cost"]:
            return "insufficient"
        return "support_full" if len(row(state,side+4))>=4 else ""
    if unit["zone"] not in BOARD:
        return "off_board"
    if unit["entered"]>=state["turn"] and "Blitz" not in unit["words"]:
        return "summoning"
    if kind=="move":
        if unit["zone"] != side+4 or unit["moved"]:
            return "moved"
        if funds < face["operation_cost"]:
            return "insufficient"
        if state["front"]==3-side:
            return "opposing_front"
        return "front_full" if len(row(state,7))>=5 else ""
    if not unit["left"]:
        return "spent"
    target = _target(state,action["target"])
    if not target or target["zone"] not in BOARD or target["side"]==side:
        return "wrong_target"
    if funds < face["operation_cost"]:
        return "insufficient"
    if face["kind"] not in ("artillery","bomber") and _guarded(state,target):
        return "guarded"
    if unit["zone"]!=7 and target["zone"]!=7 and face["range"]<2:
        return "out_of_range"
    return ""


def options(state, profiles):
    if state["ended"]:
        return []
    side = state["active"]
    targets = [HQ[3-side]]+[c["id"] for c in state["units"] if c["zone"] in BOARD and c["side"]!=side]
    moves = []
    for c in state["units"]:
        if c["side"]!=side:
            continue
        if c["zone"]==side+2:
            moves.append(step("play",c["id"]))
        elif c["zone"] in BOARD:
            moves.append(step("move",c["id"]))
            moves.extend(step("attack",c["id"],uid)for uid in targets)
    return [m for m in moves if not _reason(state,profiles,m)]+[step("end")]


def _finish(state,side,harm):
    state["hq"][side-1] -= harm
    if state["hq"][side-1]<=0:
        state.update(ended=True,winner=3-side)
    return state["hq"][side-1]


def _switch(state):
    side = 3-state["active"]
    ix = side-1
    state.update(active=side, turn=state["turn"]+1, spent=0)
    state["slots"][ix] = min(12,state["slots"][ix]+1)
    state["credits"][ix] = state["slots"][ix]
    for card in state["units"]:
        if card["zone"] in BOARD and card["side"]==side:
            card.update(hit=False,moved=False,left=_quota(card["words"]),strikes=0)
    deck = row(state,side)
    if not deck:
        state["fatigue"][ix] += 1
        _finish(state,side,state["fatigue"][ix])
    else:
        hand_size = len(row(state,side+2))
        if hand_size>=9:
            deck[0]["zone"] = 8
        else:
            # The engine retains existing hand slot numbers. The query order
            # breaks ties by instance ID; hands[] reports that separate order.
            deck[0].update(zone=side+2,slot=hand_size)


def _normalize(state,location):
    occupants = row(state,location)
    for ix,c in enumerate(occupants,int(location in (5,6))):
        c["slot"] = ix
    if location==7 and not occupants:
        state["front"]=0


def _strike(state,profiles,a,d):
    is_hq = d["id"] in (1,41)
    kind = profiles[a["key"]]["stats"]["kind"]
    enemy = None if is_hq else profiles[d["key"]]["stats"]["kind"]
    shock = "Shock" in a["words"]
    no_reply = is_hq or shock or kind=="artillery" or enemy=="bomber" or (kind=="bomber" and enemy!="fighter")
    incoming = 0 if no_reply else d["attack"]
    ambush = not is_hq and not d["hit"] and "Ambush" in d["words"] and incoming >= a["defense"]
    outgoing = 0 if ambush else a["attack"]
    a.update(left=a["left"]-1,strikes=a["strikes"]+1,moved=a["moved"] or kind!="tank")
    if shock and not is_hq:
        a["words"].remove("Shock")
    if is_hq:
        remaining = _finish(state,d["side"],outgoing)
    else:
        d["hit"]=True
        d["defense"] -= outgoing
        a["defense"] -= incoming
        remaining = d["defense"]
        for card in (d,a):
            if card["defense"] <= 0:
                old = card["zone"]
                card["zone"] = 8
                _normalize(state,old)
    return dict(attackerCardID=a["id"], defenderCardID=d["id"], damageDefender=outgoing,
                damageAttacker=incoming, attackerAttackLeft=a["attack"], defenderDefense=remaining)


def apply(state,profiles,action):
    require(type(action) is dict and set(action)=={"op","actor","target"}
            and action==step(**action), "command_shape")
    op = action["op"]
    reason = _reason(state,profiles,action)
    out = deepcopy(state)
    log = dict(accepted=not reason,reason=reason,actions=[],strikes=[],after=out)
    if reason:
        return log
    log["actions"] = list(RECORD[op])
    if op=="end":
        _switch(out)
    else:
        side = out["active"]
        piece = _unit(out,action["actor"])
        face = profiles[piece["key"]]["stats"]
        price = face["cost"] if op=="play" else face["operation_cost"]
        out["credits"][side-1] -= price
        if op=="play":
            piece.update(zone=side+4,slot=1+len(row(out,side+4)),entered=out["turn"])
        else:
            out["spent"] += price
            if op=="move":
                out["front"]=side
                piece.update(zone=7,slot=len(row(out,7)),moved=True)
                if face["kind"]!="tank":
                    piece["left"]=0
                _normalize(out,side+4)
            else:
                log["strikes"] = [_strike(out,profiles,piece,_target(out,action["target"]))]
    ordered(out)
    return log


def simulate(start,profiles,steps):
    validate_profiles(profiles)
    require(type(steps) is list and len(steps)<=256, "prefix_size")
    state = initialize(start,profiles)
    result = dict(before=state,initial_choices=options(state,profiles),logs=[])
    for command in steps:
        entry = apply(state,profiles,command)
        state = entry["after"]
        entry.update(command=command.copy(), options=options(state,profiles))
        result["logs"].append(entry)
    return result
