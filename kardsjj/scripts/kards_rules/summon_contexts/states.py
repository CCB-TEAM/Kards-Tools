"""Rebuild payment, generation and observed follow-up effects independently of the engine."""
from ..bytecode import require
from ..damage_contexts.settlement import _hq
from ..deck_contexts.receipts import movement
from ..storage import digest
from ..turn_contexts.states import piece, zone
from ..veteran_contexts.verification import _template, _unit
from . import fixtures as fx, receipts, selection


def initial(row, data, seed):
    case = row["scene"]
    owner = case["owner"]
    cards = [dict(_hq(k,side),is_revealed=False,pinned_turns=0,variables={}) for k,side in ((1,owner),(41,3-owner))]
    templates, front = {}, 0
    for e in case["entities"]:
        p = data["definitions"][e["name"]]
        templates[e["name"]] = _template(p)
        actor = owner if e["player"]==1 else 3-owner
        place = {"hand":actor+2, "deck":actor, "support":actor+4, "front":7}[e["zone"]]
        if place==7:
            require(front in (0,actor), "mixed_front")
            front = actor
        card = piece(p,e["id"],actor,place,e["slot"],5 if place>=5 else -1)
        if e["id"]==case["receiver"]:
            card["defense"] -= case["amount"]
            require(0 < card["defense"] <= card["max_defense"], "invalid_wound")
        cards.append(card)
    require(row["templates"]==[templates[k] for k in sorted(templates)], "unconfirmed_source_template")
    state = dict(active=owner,front=front,turn=7,credits=case["slots"],opposing=10,max=12,opponent_max=12,
                 hq=[20,20],cursor=0,seed=seed&0xFFFFFFFF,units=sorted(cards,key=lambda c:c["id"]),
                 battle=[c["id"] for c in cards],effects=0,is_finished=False,winner=0,winner_reason="")
    for place in range(1,8):
        current = zone(state,place)
        require([c["slot"] for c in current]==list(range(len(current))) and
                len(current)<=(5 if place>=5 else 9 if place>=3 else 40), "invalid_initial_position")
    state.update(deck=[c["id"] for c in zone(state,owner)],enemy_deck=[c["id"] for c in zone(state,3-owner)])
    require(digest(state)==digest(row["initial"]) and len(set(state["battle"]))==len(cards),
            "different_starting_board")
    return state


def _payment(state,row,window,pred,data):
    case = row["scene"]
    owner = state["active"]
    source = _unit(state,31)
    signals, moves = [], []
    if case["warmup"]:
        old = _unit(state,22)
        old["zone"] = 8
        moves.append(dict(pos=0,id=22,to=8,slot=1,reason="Destroyed",**{"from":owner+4}))
        signals.append(dict(kind="event",source=31,target=22,name="OnOtherCardDestroyed",
                            args=[22,42,False,owner+4,False,False]))
        applies = data["definitions"][old["name"]]["stats"]["faction"]=="Soviet"
        before = [x for x in row["receipts"] if x["fn"] in receipts.WRITE and x["start"]<=row["setup"]]
        require([r["fn"] for r in before]==(["JSON_AddToIntArray","PersistCustomFields"] if applies else [])
                and row["actions"]==(5 if applies else 4) and row["history"][2]["parts"]==["ZActionDestroyUnit"],
                "missing_prior_destroy")
        if applies:
            key = pred["history_key"]
            require(before[0]["inputs"]==[31,key,22,None] and before[1]["inputs"]==[31,False],
                    "different_memory_write")
            source["fields"][key]="22"
    else:
        require(row["actions"]==0,"unknown_prelude")
    if case["receiver"] and case["pack"]!="short":
        source["variables"]["targetOverride"] = None if row["legal"] else 22
    require(digest(state)==digest(row["before"]), "preplay_mutation")
    if not window:
        require(row["moved"]==moves and digest(row["after"])==digest(state),"illegal_movement")
        return 0,signals,[],[]
    require(source["zone"]==owner+2 and source["owner"]==owner and source["name"]==case["name"]
            and source["cost"]==state["credits"]>0 and source["slot"]==len(zone(state,owner+2))-1
            and row["history"][row["actions"]]==dict(name="XActionPlayCardFromHand",actor=owner,turn=7,parts=[]),
            "unbound_payment")
    cost = source["cost"]
    state["credits"] -= cost
    order = data["definitions"][case["name"]]["stats"]["kind"]=="order"
    if case["warmup"]:
        _unit(state,22)["slot"]=0
    source.update(zone=8 if order else owner+4,
                  slot=len(zone(state,8)) if order else len(zone(state,owner+4)),entered_play_on_turn=7)
    moves.append(dict(pos=window["start"],id=31,to=source["zone"],slot=source["slot"],
                      reason="PlayCardPlayerMove",**{"from":owner+2}))
    require(row["moved"]==moves and digest(window["before"])==digest(state),"payment_window_mismatch")
    play = "ZActionPlayOrderCardFromHand" if order else "ZActionPlayCardFromHand"
    return cost,signals,[movement(play,instigatorID=31,targetCardID=case["receiver"],playedDirectly=1)],[play]


def _child(row, state, data, pred, action, index, key, signals, moves, parts):
    uid = 7001+index
    actor = state["active"]
    raw, check, event = row["created"][index],row["checks"][index],row["evidence"][index]
    require(key in data["profiles"] and key in (data["programs"].keys()|data["static_only"].keys())
            and key not in data["opaque"] and not data["profiles"][key]["differing_fields"]
            and not data["profiles"][key]["suppression_trigger_count"], "undeclared_creation")
    p = data["definitions"][key]
    require(uid not in state["battle"] and check["previous_intact"] and len(check["added"])==1
            and check["added"][0]["same"] and check["added"][0]["returned"]
            and check["result"]==action["result"]==uid and check["fn"]==action["fn"]==event["fn"]==pred["function"]
            and check["start"]==action["start"]<=raw["pos"]<=check["end"]==action["end"]
            and check["is_object"] is pred["hand"] and check["is_integer"] is not pred["hand"]
            and row["trace"][check["start"]-1]["pc"]==pred["pc"]
            and action["source"]==action["subject"]==31, "unbound_creation")
    family = pred["family"]
    if pred["hand"]:
        place = actor+2
        expected = [actor,key,31,pred["seen"],False,False,"",None,0,uid-1 if index else None]
        require(event==dict(fn=fx.HAND,spawner=31,count=1,side=actor,key=key,ids=[uid],zone="hands")
                and len(zone(state,place))<9,"unknown_hand_entry")
        c = piece(p,uid,actor,place,len(zone(state,place)))
        if family=="front":
            c["fields"]["countdown_timer"]="1"
            signals.append(dict(kind="event",source=uid,target=uid,name="OnCreateCard",args=[]))
            parts.append("ZActionPersistCustomFields")
        require(raw==dict(pos=action["end"] if family=="front" else action["start"],unit=c,template=_template(p)),
                "wrong_hand_template")
        c["card_seen"] = pred["seen"]
    else:
        target = _unit(state,22) if family=="exile" else None
        front = bool(target and target["zone"]==7)
        place = 7 if front else actor+4
        requested = target["slot"]+1 if target else 1 if family=="infantry" else -1
        slot = len(zone(state,place))
        require(slot<5 and requested in (-1,slot) and (not front or state["front"]==actor),
                "unsafe_board_slot")
        expected = [actor,front,key,31,None,pred["blitz"],requested,0,False,False,None,pred["entry_flag"]]
        method = 6 if pred["entry_flag"] else 3
        require(event["flag"] is pred["entry_flag"] and event["method"]==method and event["spawner"]==31
                and event["spawned"]==uid and "Covert" not in p["keywords"],"unknown_entry_method")
        c = piece(p,uid,actor,place,0)
        require(raw==dict(pos=action["start"],unit=c,template=_template(p)), "wrong_board_template")
        c.update(slot=slot,entered_play_on_turn=7)
        if pred["blitz"]:
            c["words"] = sorted(set(c["words"])|{"Blitz"})
        if family=="random_hit":
            signals.append(dict(kind="event",source=uid,target=uid,name="OnEnterPlay",args=[method]))
    require(digest(action["inputs"])==digest(expected),"unbound_spawn_arguments")
    parts.append("ZActionSpawnCard")
    moves.append(movement("ZActionSpawnCard",cardID=uid,location=place))
    if family=="generated_event":
        signals.append(dict(kind="event",source=uid,target=uid,name="OnCardSpawnedInHand",args=[actor]))
        source = _unit(state,31)
        require(p["stats"]["kind"]=="order" and source["attack"]>0 and
                data["definitions"][source["name"]]["stats"]["kind"]=="bomber", "unknown_entry_discount")
        c["cost"]=max(0,c["cost"]-source["attack"])
        parts.append("ZActionSetKreditCost")
    require(digest(c)==digest(check["added"][0]["unit"]), "unconfirmed_immediate_effect")
    state["battle"].append(uid)
    state["units"].append(c)
    return dict(id=uid,key=key,zone=place,slot=c["slot"],cause=31,position=check["start"],end=check["end"],
                pc=pred["pc"],slot_name=pred["slot"],param=pred["pin"],integer_readback=True,
                implicit_hand=bool(pred["hand"] and pred["implicit"]),method=event.get("method"),
                template_sha256=digest(_template(p)),immediate_sha256=digest(c))


def _discard(state,uid,hand,source,parts,moves):
    owner = state["active"]
    who = "Left" if owner==1 else "Right"
    c = _unit(state,uid)
    require(c["zone"]==(owner+2 if hand else owner) and c["owner"]==owner, "unavailable_discard")
    c["zone"] = 8
    parts.append("ZActionDiscardCard")
    if hand:
        for i,item in enumerate(zone(state,owner+2)):
            item["slot"]=i
        moves.append(movement("ZActionDiscardCard",cardID=uid,discarderID=source,oldLocation="Hand_"+who))
    else:
        state["deck"].remove(uid)
        moves.append(movement("ZActionDiscardCard",cardID=uid,discarderID=source,oldLocation="Deck_"+who,
                              skipTriggers=1))


def _damage(state,row,uid,source,amount,parts):
    c = _unit(state,uid)
    old = c["defense"]
    require(0<amount<old and not c["heavy_armor"] and not c["words"],"unmodelled_potential_death")
    c["defense"] -= amount
    applied, = row["applied"]
    require(applied==dict(source=source,target=uid,amount=amount,value=amount,before=old,after=c["defense"],
                          combat=False,counter=False,redirected=False,destroyed=False,pos=applied["pos"]),
            "different_damage_result")
    parts.append("ZActionDamageCard")


def _modify(state,uid,attack,defense,operation,parts):
    c = _unit(state,uid)
    if attack:
        c["attack"]+=attack
        parts.append("ZActionGainAttack")
    if defense:
        c["defense"]+=defense
        c["max_defense"]+=defense
        if uid==1:
            state["hq"][0]+=defense
        parts.append("ZActionGainDefense")
    if operation is not None:
        c["operation"]=operation
        parts.append("ZActionChangeOperationCost")


def settle(row, window, data, seed):
    scene = row["scene"]
    pred = data["predicates"][scene["name"]]
    family = pred["family"]
    state = initial(row,data,seed)
    cost,signals,moves,parts = _payment(state,row,window,pred,data)
    active = bool(window and scene["enabled"])
    plan = selection.bindings(row,window,state,data,pred) if active else dict(pool=[],selected=[],rng=None,expected=[])
    selected, names = plan["selected"],plan["expected"]
    commands = sorted([r for r in row["receipts"] if window and r["start"]>window["start"]
                       and r["fn"] in receipts.WRITE],key=lambda r:r["start"])
    generated = [r for r in commands if r["fn"] in fx.FUNCTIONS]
    require(row["requested"]==names and len(names)==len(generated)==len(row["created"])==len(row["checks"])
            ==len(row["evidence"]), "incomplete_creation_list")
    discarded, creations, hits = [],[],[]
    expected = []

    def action(fn,args,source=31,result=None):
        expected.append((fn,source,args,result))

    def boost(uid,attack,defense,operation=False):
        if attack:
            action("ChangeAttack",[uid,31,attack,1,False,None])
        action("ChangeDefense",[uid,31,defense,1,False,None])
        if operation:
            action("ChangeOperationCost",[uid,31,-1,1,False,False,False])
        _modify(state,uid,attack,defense,max(0,_unit(state,uid)["operation"]-1) if operation else None,parts)

    def damage(uid,source,amount):
        action("DamageCard",[uid,amount,source,False,False,False,None])
        _damage(state,row,uid,source,amount,parts)
        hits.append(dict(source=source,target=uid,amount=amount))

    variables = _unit(state,31)["variables"]
    if plan["rng"]:
        roll = plan["rng"]
        state.update(seed=roll["end"],cursor=len(roll["ranges"]))
        action("GetRandomCard",[plan["pool"],False,None],result=roll["selected"])
    if active:
        if family=="replace_hand":
            for uid in selected:
                _discard(state,uid,True,31,parts,moves)
                action("DiscardCardFromHand",[uid,31,False,False,None],result=True)
                discarded.append(uid)
            variables["count"]=len(selected)
        if family=="enemy_order":
            variables["possibleOrders"]=plan["pool"]
        if family=="front":
            local, = row["private_calls"]
            pg = data["programs"][scene["name"]]
            value, = [s["src"]["int"] for s in pg["locals"]["GetPlayFromHandDamage"] if s.get("dst")=="damage"]
            require(local["inputs"]==dict(targetCard=22) and local["outputs"]==dict(damage=value),
                    "unknown_damage_formula")
            damage(22,31,value)
        if family=="heal":
            c = _unit(state,22)
            amount = c["max_defense"]-c["defense"]
            require(amount==scene["amount"]>0, "invalid_heal")
            action("FullyHealCard",[22,31,None],result=[amount])
            c["defense"]=c["max_defense"]
            parts.append("ZActionHealCard")
        if family=="tank":
            variables["tempCard"]=22
            boost(22,2,1)
    for index,(key,call) in enumerate(zip(names,generated,strict=True)):
        entry = _child(row,state,data,pred,call,index,key,signals,moves,parts)
        creations.append(entry)
        uid = entry["id"]
        child = _unit(state,uid)
        action(pred["function"],call["inputs"],result=uid)
        if family=="front":
            action("SetCountdown",[uid,1,None],source=uid,result=True)
        if family=="generated_event":
            source = _unit(state,31)
            require([(x["fn"],x["inputs"],x["outputs"]) for x in row["private_calls"]]==[
                    ("GetHighestBomberAttack",{},dict(highestAttack=source["attack"])),("CheckAndUpdateCost",{}, {})],
                    "unconfirmed_discount_reader")
            action("ChangeKreditCost",[uid,uid,-source["attack"],0,False,None],source=uid)
        if family=="replace_hand":
            action("ChangeOperationCost",[uid,31,1,2,False,False,False])
            _modify(state,uid,0,0,1,parts)
        if family=="enemy_order":
            boost(1,0,child["cost"])
        if family in ("infantry","destruction"):
            cause = 31 if family=="destruction" else 0
            if family=="destruction":
                action("CustomAbilityAdd",["trigger",uid,31,False,False,False,None],result=False)
                child["abilities"]["trigger"]=[31]
                parts.append("ZActionCustomAbilityAdd")
            original, = selected
            action("DiscardCardFromDeck",[original,cause,True,False,None],result=True)
            _discard(state,original,False,cause,parts,moves)
            discarded.append(original)
            variables["unitFound"]=True
        if family=="exile":
            variables.update(tempCard=22,spawnedCard=uid)
            if child["zone"]==7:
                variables["spawninfront"]=True
            for k in (22,uid):
                boost(k,1,1,True)
        if family=="random_hit" and selected:
            variables.update(OppositeUnits=plan["pool"],tmpTarget=selected[0])
            damage(selected[0],uid,child["attack"])
    require(digest(expected)==digest([(r["fn"],r["source"],r["inputs"],r["result"]) for r in commands]),
            "unconfirmed_effect_order")
    events = [r for r in row["trace"] if r["kind"]=="event"]
    require(digest(signals)==digest(events) and len(hits)==len(row["applied"]), "unexpected_secondary_callback")
    histories = row["history"][row["actions"]+1:]
    require(parts==[x for h in histories for x in h["parts"]] and moves==row["movements"],
            "unconfirmed_action_chain")
    require(digest(state)==digest(row["after"]) and (not window or digest(state)==digest(window["after"])),
            "different_final_board")
    return dict(cost=cost,pool=plan["pool"],selected=selected,rng=plan["rng"],discarded=discarded,
                generated=creations,hits=hits,signals=signals,steps=parts,dependencies=sorted(set(names)),
                before_sha256=digest(row["before"]),final_sha256=digest(state),
                window_before=digest(window["before"]) if window else None,
                window_after=digest(window["after"]) if window else None)
