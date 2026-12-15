"""Recompute the visible choices from actual in-memory cards and check the continuation queue."""
from ..bytecode import require
from ..pool_choices import _shuffle
from ..storage import digest
from ..turn_contexts.states import zone
from ..veteran_contexts.verification import _unit
from . import fixtures as fx


def _items(cards):
    return [{k:c[k] for k in ("id","name","owner","zone","slot","cost","card_seen")} for c in cards]


def _hand(row,state,data,pred,call):
    family=pred["family"]
    require(not row["offers"] and call["inputs"]==[31,None] and call["result"] is None
            and call["cursor"]==state["cursor"]==0 and call["consumed"]==0, "wrong_hand_request")
    cards=zone(state,state["active"]+2)
    filters=row["filters"]
    checked=[f for f in row["output_frames"] if f["body"]=="IsValidHandTarget"]
    all_allowed=family=="draw_discard"
    require(len(checked)==(0 if all_allowed else len(cards)), "wrong_filter_count")
    matched=[]
    for i,(card,q) in enumerate(zip(cards,filters,strict=True)):
        uid=card["id"]
        key=card["name"]
        kind=data["definitions"][key]["stats"]["kind"]
        require(q["source"]==31 and uid==q["target"] and call["start"]<=q["position"]<=call["end"],
                "wrong_hand_candidate")
        if all_allowed:
            require(q["output"] is None and q["position"]==call["start"]
                    and "IsValidHandTarget" not in data["programs"][row["scene"]["name"]].get("locals",{}),
                    "missing_filter_program")
        else:
            f=checked[i]
            require(f["source"]==31 and f["local"] and f["end"]==q["position"]
                    and f["start"]==(filters[i-1]["position"] if i else call["start"]), "wrong_filter_order")
            tests=[r for r in row["receipts"] if f["start"]<r["start"]<=f["end"]]
            if family=="air_discard":
                eligible=kind in ("fighter","bomber")
                expected=[("IsAirUnit",eligible)]
            elif family=="cheap_copy":
                unit=kind in {"fighter","bomber","tank","infantry","artillery"}
                eligible=unit and card["cost"]<=3
                expected=[("IsUnit",unit),("getTotalKreditCost",card["cost"])]
            else:
                require(family=="tag_discard" and key in data["labels"],"unknown_tag_source")
                eligible=pred["tag"] in data["labels"][key]
                expected=[("getHasGameplayTag",eligible)]
                require(tests[0]["inputs"]==[[pred["tag"]],None],"wrong_tag_input")
            out=q["output"]
            require(all(r["subject"]==uid and r["source"]==31 for r in tests)
                    and digest([(r["fn"],r["result"]) for r in tests])==digest(expected)
                    and out["isIt"] is eligible and bool(out["reason"]) is not eligible,"different_hand_predicate")
            if not eligible:
                continue
        matched.append(card)
    return matched,[],[]


def _offer(row,state,pred,call,i):
    family=pred["family"]
    side=state["active"]
    if family=="enemy_hand":
        place=3-side+2
    elif family=="own_deck" or i==1:
        place=side
    else:
        place=3-side
    cards=zone(state,place)
    ids=[c["id"] for c in cards]
    seen=family=="enemy_hand"
    require(not row["filters"] and call["inputs"]==[31,False,False,None] and type(call["result"]) is int
            and call["result"]==0 and call["cursor"]==state["cursor"] and call["consumed"]==len(cards)
            and len(cards)>=3, "wrong_offer_request")
    f,=[f for f in row["output_frames"] if f["body"]=="GetChooseSpawnCards" and f["start"]==call["start"]]
    require(f["local"] and f["source"]==31 and f["end"]==call["end"], "wrong_offer_frame")

    def receipt(items):
        return dict(source=31,position=call["end"],seen=seen,keep=False,items=_items(items),
                    seed=state["seed"],cursor=state["cursor"])

    source,shuffled=row["offers"][2*i:2*i+2]
    require(digest(source)==digest(dict(receipt(cards),valid=True)), "candidate_pool_mismatch")
    order,seed=_shuffle(ids,state["seed"],False)
    state.update(seed=seed,cursor=state["cursor"]+len(ids))
    offered=[_unit(state,uid) for uid in order]
    require(digest(shuffled)==digest(receipt(offered)), "invalid_pool_shuffle")
    _unit(state,31)["variables"]["PossibleCards"]=order
    if seen:
        for card in offered[:3]:
            card["card_seen"]=True
    return offered[:3],ids,order


def request(row,state,data,pred,i,call):
    scene=row["scene"]
    reply=row["replies"][i]
    hand=pred["selector"]==fx.HAND
    kind="hand" if hand else "develop"
    require(call["fn"]==pred["selector"] and call["source"]==call["subject"]==31
            and row["trace"][call["start"]-1]["pc"]==pred["pc"] and call["end"]<=reply["position"],
            "wrong_request_site")
    cards,pool,shuffled=(_hand(row,state,data,pred,call) if hand else _offer(row,state,pred,call,i))
    pick=scene["picks"][i]
    require(-1<=pick<len(cards) or (pick==0 and not cards and scene["pack"]=="empty"),"invalid_reply_index")
    uid=None if pick<0 else cards[pick]["id"] if cards else 0
    option=dict(source=31,kind=kind,id=uid,empty=uid==0)
    lifecycle=dict(source=31,position=reply["position"],deferred=pred["wait"],awaiting=pred["wait"],
                   stop_further_actions=False,pending=0)
    require(digest(reply)==digest(dict(lifecycle,kind=kind,id=uid,empty=uid==0,pick=pick,actual=True,
                                       items=_items(cards),before=state))
            and digest(option)==digest(row["options"][i]), "wrong_reply_source_or_state")
    start,end=row["responses"][2*i:2*i+2]
    require(start==dict(lifecycle,phase="begin",hand_target=None), "reply_not_dequeued")
    if uid is None:
        require(end==dict(start,phase="declined"), "declined_reply_continued")
    else:
        next_reply=i+1<len(row["replies"])
        pos=row["replies"][i+1]["position"] if next_reply else row["windows"][i]["end"]
        require(end==dict(start,phase="end",position=pos,deferred=False,pending=int(next_reply),
                          awaiting=next_reply,hand_target=uid if hand else None), "reply_not_consumed")
    return dict(candidates=[c["id"] for c in cards],pool=pool,shuffled=shuffled,pick=pick,selected=uid,
                name=None if uid in (None,0) else _unit(state,uid)["name"],
                event_target=(uid if hand else 7001+i) if uid is not None else None,
                position=reply["position"],deferred=pred["wait"],declined=uid is None)
