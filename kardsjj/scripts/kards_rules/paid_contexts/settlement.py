"""Reprice the action and replay only the additional state transitions from primitive arguments."""
from collections import Counter
from copy import deepcopy

from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..damage_contexts.settlement import _piece
from ..storage import digest


MODIFIERS = {"ChangeAttack":"attack", "ChangeDefense":"defense", "ChangeKreditCost":"cost",
             "ChangeOperationCost":"operation", "ChangeHeavyArmor":"heavy_armor"}
WRITES = set(MODIFIERS) | {"JSON_SetBool", "JSON_SetInt", "JSON_AddToIntArray",
          "GiveBlitz", "GiveShock", "DamageCard", "PinUnit", "SetCardSeen", "SpawnCardInHandBySide",
          "DrawCardsFromDeckBySide", "GainKreditSlot", "CustomName1Add", "CustomName2Add", "GetRandomCard"}


def snapshot(raw):
    # Blueprint temporaries get their own receipts. Persisted fields are part of the public transition.
    data = deepcopy(raw)
    units = data.pop("units")
    data["units"] = {c["id"]:{k:v for k,v in c.items() if k != "variables"} for c in units}
    require(len(data["units"]) == len(units), "duplicate_entity")
    return data


def diff(a, b):
    updates = []
    def compare(x, y, entity):
        for k in sorted(x.keys() | y.keys()):
            if k != "units" and x.get(k) != y.get(k):
                updates.append(dict(id=entity, field=k, before=x.get(k), after=y.get(k)))
    compare(a, b, None)
    for k in sorted(a["units"].keys() | b["units"].keys()):
        compare(a["units"].get(k, {}), b["units"].get(k, {}), k)
    return updates


def price(row, scene, defs, seed):
    before, after = snapshot(row["before"]), snapshot(row["after"])
    owner = scene["owner"]
    active = owner if scene["actor"]==1 else 3-owner
    side = "credits" if owner == active else "opposing"
    uid = scene["actor_id"]
    key = scene["witness"]
    actor, source = before["units"][uid], before["units"][31]
    definition = defs[key]["stats"]
    cost = min(3, definition["cost"]) if scene["captured"] else definition["cost"]
    credits = scene["budget"] - scene["prior"]*defs["fixture_order"]["stats"]["cost"]
    require(before["active"] == active and before["turn"] == 7 and before["seed"] == seed
            and before[side] == credits and before["max"] == before["opponent_max"] == scene["slots"]
            and source["name"] == scene["name"] and source["owner"] == owner
            and actor["name"] == key and actor["owner"] == active and actor["zone"] == active+2
            and actor["is_salvaged"] == scene["captured"] and actor["cost"] == row["charge"] == cost
            and row["actor"] == uid, "initial_cost_or_owner")
    eligible = credits >= cost
    require(row["acted"] == row["allowed"] == eligible, "unexpected_play_result")
    result = dict(id=uid, source=31, payer=active, cost=cost, before=credits, after=after[side],
                  paid=cost if eligible else 0, allowed=eligible, zone=[actor["zone"]], slot=[actor["slot"]])
    if not eligible:
        require(not row["receipts"] and not row["omitted"] and not row["created"] and not row["moved"]
                and not row["actions"] and row["before"] == row["after"] and bool(row["reason"]),
                "illegal_play_changed_state")
        return result
    final = after["units"][uid]
    destination = 8 if definition["kind"] == "order" else active+4
    slot = sum(1 for c in before["units"].values() if c["zone"] == destination and c["owner"] == active)
    moves = [m for m in row["moved"] if m["id"]==uid]
    require(len(moves)==1 and moves[0]["from"]==active+2 and moves[0]["to"]==destination
            and moves[0]["reason"]=="PlayCardPlayerMove" and moves[0]["slot"]==slot
            and final["zone"]==destination and final["slot"]==slot and final["owner"]==active
            and final["name"]==key and final["entered_play_on_turn"]==7
            and after["played"]==before["played"]+[uid], "wrong_play_destination")
    # A played order may independently spend additional credits. Keep that separate from the debit.
    adjustments = [q["inputs"][1] for q in row["queries"] if q["fn"]=="GiveKreditsBySide"
                   and q["source"]==uid and q["inputs"][0]==active and q["inputs"][2]==uid]
    require(after[side] == credits-cost+sum(adjustments), "wrong_debit")
    return dict(result, extra=adjustments, zone=[actor["zone"],destination], slot=[actor["slot"],slot])


def _draw(state, count, result, owner):
    units = list(state["units"].values())
    deck = sorted([c for c in units if c["zone"]==owner and c["owner"]==owner],key=lambda c:c["slot"])
    hand = sum(c["zone"] == owner+2 for c in units)
    require(0<count<=len(deck) and hand+count<=12 and result==[c["id"] for c in deck[:count]],
            "wrong_drawn_entity")
    for i, c in enumerate(deck[:count]):
        c.update(zone=owner+2,slot=hand+i)


def _create(state, args, result, data, owner, deps):
    key = args[1]
    require(args[0]==owner and args[2]==31 and key in data["profiles"] and result not in state["units"]
            and result>=7000 and args[3:6]==[True,False,False], "wrong_spawn_request")
    hand = sum(c["zone"]==owner+2 for c in state["units"].values())
    require(hand<12 and key in data["programs"], "missing_child_definition")
    card = _piece(data["definitions"][key],result,owner,owner+2,hand)
    card.update(pinned_turns=0, is_revealed=False, card_seen=args[3])
    state["units"][result] = card
    deps.add(key)


def _mutate(state, row, req, data, owner, deps):
    fn, args, result = req["fn"], req["inputs"], req["result"]
    units = state["units"]
    require(req["source"]==31 and (not req["consumed"] or fn=="GetRandomCard"), "unbound_mutator")
    if fn in MODIFIERS:
        uid, frm, value = args[:3]
        require(frm == 31 and type(value) is int and args[3] in (0,1), "bad_modifier")
        card = units[uid]
        card[MODIFIERS[fn]] += value
        if fn=="ChangeDefense":
            if uid in (1,41):
                state["hq"][int(uid==41)] += value
                card["max_defense"] = max(card["defense"], card["max_defense"])
            else:
                card["max_defense"] += value
        if fn=="ChangeHeavyArmor":
            card["words"] = sorted(set(card["words"]) | {"HeavyArmor"})
    elif fn=="GainKreditSlot":
        require(args==[31,owner] and state["max"]<=24, "wrong_slot_owner")
        state["max"] = min(state["max"]+1,24)
    elif fn=="DrawCardsFromDeckBySide":
        require(args[:2]==[31,owner] and args[3:5]==[False,False], "other_draw_flags")
        _draw(state,args[2],result,owner)
    elif fn=="GetRandomCard":
        options = args[0]
        require(options and len(set(options))==len(options) and args[1] is False and
                all(units[k]["owner"]!=owner and units[k]["zone"] in (5,6,7) for k in options), "random_candidates")
        rng = draw(state["seed"],options)
        require(req["cursor"]==state["cursor"] and result==rng["selected"] and
                req["consumed"]==len(rng["ranges"]), "random_selection")
        state["seed"] = rng["end"]
        state["cursor"] += req["consumed"]
    elif fn=="DamageCard":
        uid, amount, dealer = args[:3]
        card = units[uid]
        matches = [v for v in row["applied"] if v["source"]==31 and v["target"]==uid and
                   v["before"]==card["defense"] and v["value"]==v["amount"]==amount and
                   not any(v[k] for k in ("combat","counter","redirected","destroyed"))]
        require(dealer==31 and args[3:6]==[False]*3 and 0<amount<card["defense"] and len(matches)==1
                and matches[0]["after"]==card["defense"]-amount, "damage_not_supported")
        card["defense"]-=amount
        if uid in (1,41):
            state["hq"][int(uid==41)]-=amount
    elif fn in ("GiveBlitz","GiveShock","PinUnit"):
        card = units[args[0]]
        require(args[1]==31, "keyword_source")
        if fn!="GiveBlitz":
            card["words"]=sorted(set(card["words"]) | {"Pinned" if fn=="PinUnit" else "Shock"})
        if fn!="GiveShock":
            ability = "pinned" if fn=="PinUnit" else "blitz"
            require(ability not in card["abilities"], "overlapping_ability")
            card["abilities"][ability]=[31]
        if fn=="PinUnit":
            require(card["pinned_turns"]==0 and card["owner"]!=owner, "existing_or_friendly_pin")
            card["pinned_turns"]=3
    elif fn=="SetCardSeen":
        require(args[:2]==[31,31], "unexpected_seen_target")
        units[31]["card_seen"]=True
    elif fn=="SpawnCardInHandBySide":
        _create(state,args,result,data,owner,deps)
    elif fn in ("CustomName1Add", "CustomName2Add"):
        field = fn[0].lower()+fn[1:-3]
        slot = units[req["receiver"] or 31]["fields"]
        require(field not in slot and type(args[0]) is str, "unknown_custom_field")
        slot[field]=args[0]
    elif fn in ("JSON_SetBool","JSON_SetInt","JSON_AddToIntArray"):
        uid, field, value = args[:3]
        require(uid==31 and field not in units[uid]["fields"] and
                type(value) is (bool if fn=="JSON_SetBool" else int), "unknown_prior_json")
        units[uid]["fields"][field]=str(int(value))
    else:
        raise ValueError("unknown_transition")


def replay(active, control, data):
    scene = active["scene"]
    start = snapshot(control["after"])
    state = deepcopy(start)
    owner = scene["owner"]
    deps = {k for k in (scene["witness"],scene["ally"],scene["opponent"]) if k in data["profiles"]}
    operations = []
    def signature(req):
        return digest([req["fn"],req["receiver"],req["inputs"],req["source"],req["result"]])
    kept = Counter(signature(q) for q in control["queries"] if q["fn"] in WRITES)
    for req in sorted(active["queries"],key=lambda r:r["start"]):
        if req["fn"] not in WRITES:
            continue
        key = signature(req)
        if kept[key]:
            kept[key]-=1
            continue
        require(req["start"] >= active["receipts"][0]["start"], "mutation_before_callback")
        _mutate(state,active,req,data,owner,deps)
        operations.append(dict(fn=req["fn"], inputs=req["inputs"], position=req["start"], result=req["result"]))
    require(not any(kept.values()), "baseline_effect_missing")
    expected = snapshot(active["after"])
    require(digest(state)==digest(expected), "unexplained_final_change")
    changes = diff(start,expected)
    return dict(operations=operations, changes=changes, dependencies=sorted(deps),
                replay_sha256=digest(state), baseline_sha256=digest(start))
