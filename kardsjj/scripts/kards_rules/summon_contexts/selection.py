"""Reconstruct membership without trusting the VM's chosen name or subaction log."""
from ..bytecode import require
from ..catalog_contexts.filters import draw
from ..turn_contexts.states import zone
from ..veteran_contexts.verification import _unit
from . import fixtures as fx


def choices(state, data, family):
    owner = state["active"]
    if family=="enemy_order":
        return [uid for uid in state["enemy_deck"]
                if data["definitions"][_unit(state,uid)["name"]]["stats"]["kind"]=="order"]
    if family in ("infantry","destruction"):
        source = state["battle"] if family=="infantry" else state["deck"]
        eligible = []
        for uid in source:
            c = _unit(state,uid)
            if c["owner"]!=owner or c["zone"]!=owner:
                continue
            definition = data["definitions"][c["name"]]
            stats = definition["stats"]
            if stats["faction"]!="Soviet":
                continue
            if (family=="infantry" and stats["kind"]=="infantry"
                    or family=="destruction" and stats["kind"] in fx.deck.UNITS and "Destruction" in c["words"]):
                eligible.append(uid)
        return eligible
    if family=="replace_hand":
        return [c["id"] for c in zone(state,owner+2)]
    if family=="random_hit":
        return [uid for uid in state["battle"] if uid not in (1,41) and _unit(state,uid)["owner"]!=owner
                and _unit(state,uid)["zone"] in (7,7-owner)]
    if family in fx.TARGETS:
        return [22]
    return []


def bindings(row, window, state, data, pred):
    """Resolve each call by reference, checking the exact pool passed to a random choice."""
    scene = row["scene"]
    family = pred["family"]
    owner = scene["owner"]
    pool = choices(state,data,family)
    if family=="remember":
        present = _unit(state,31)["fields"].get(pred["history_key"])
        require(present in (None,"22"), "unknown_history")
        pool = [22] if present else []
    commands = [r for r in row["receipts"] if window["start"] < r["start"] <= window["end"]]
    random = [r for r in commands if r["fn"]=="GetRandomCard"]
    rng = None
    if family in ("enemy_order","random_hit") and pool:
        action, = random
        rng = draw(state["seed"],pool)
        require(action["inputs"]==[pool,False,None] and action["result"]==rng["selected"]
                and action["cursor"]==state["cursor"]==0 and action["consumed"]==len(rng["ranges"]),
                "unverified_selection")
        selected = [rng["selected"]]
    else:
        require(not random,"unexpected_random_choice")
        selected = pool if family=="replace_hand" else pool[:1]
    if family in ("infantry","destruction","enemy_order"):
        enumerator = "GetAllCards" if family=="infantry" else "GetDeckByside"
        enumerated = [r for r in commands if r["fn"]==enumerator]
        require(enumerated,"missing_enumeration")
        source = list(state["battle" if family=="infantry" else "enemy_deck" if family=="enemy_order" else "deck"])
        discard = [r for r in commands if r["fn"]=="DiscardCardFromDeck"]
        for r in enumerated:
            expected = [i for i in source if not (discard and r["start"]>discard[0]["start"] and i in selected)]
            require(r["inputs"]==([None] if family=="infantry" else [3-owner if family=="enemy_order" else owner,None])
                    and r["result"]==expected,"wrong_enumerated_zone")
        if family=="enemy_order":
            tested = [(r["subject"],r["result"]) for r in commands if r["fn"]=="IsOrder"]
            require(tested==[(i,i in pool) for i in source], "incomplete_order_filter")
    elif family=="random_hit":
        invocation, = [r for r in commands if r["fn"]=="GetAllCardsOnBoard"]
        require(invocation["result"]==[k for k in state["battle"] if _unit(state,k)["zone"] in (5,6,7)],
                "different_target_pool")
    elif family=="replace_hand":
        invocation, = [r for r in commands if r["fn"]=="GetCardsInHandBySide"]
        require(invocation["inputs"]==[owner,None] and invocation["result"]==pool, "wrong_hand")
    elif family=="remember":
        call, = [r for r in commands if r["fn"]=="JSON_GetIntArray"]
        require(call["inputs"]==[31,pred["history_key"],None,None] and call["result"]==[pool,bool(pool)],
                "failed_history_readback")
    for c in commands:
        if c["fn"]=="Array_Get":
            values,index,_ = c["inputs"]
            require(type(index) is int and 0<=index<len(values) and values[index]==c["result"],
                    "unverified_array_element")
        if c["fn"]=="GetCardFromID":
            uid = c["inputs"][0]
            require(type(uid) is int and c["result"]==uid and _unit(row["after"],uid)["id"]==uid,
                    "unresolved_card_id")
    if pred["literal"]:
        names = [pred["literal"]] * (len(pool) if family=="replace_hand" else 1)
    else:
        names = [_unit(state,uid)["name"] for uid in selected]
    return dict(pool=pool, selected=selected, rng=rng, expected=names)
