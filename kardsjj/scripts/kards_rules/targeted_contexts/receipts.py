"""Validate target gate, values passed to dispatch, output pins and native errors."""
from collections import Counter,defaultdict,deque

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.receipts import repair as standard_repair
from ..veteran_contexts.verification import _frames,_slot_signature,_unit
from . import fixtures as fx


WRITES={fx.HIT,fx.DESTROY,*fx.CHANGE}
PRIVATE={fx.LOCAL,fx.PRIOR,"MoveCards"}
ENUM={"EnumCompareFaction","EnumCompareCardLocation"}


def board(state,side=None,*,hq=False):
    return [uid for uid in state["battle"] if _unit(state,uid)["zone"] in (5,6,7)
            and (side is None or _unit(state,uid)["owner"]==side) and (hq or uid not in (1,41))]


def stats(state,data,uid):
    c=_unit(state,uid)
    return data["definitions"][c["name"]]["stats"] if uid not in (1,41) else dict(kind="hq")


def _read(item,state,data):
    fn,uid,x=item["fn"],item["subject"],item["inputs"]
    owner=state["active"]
    if fn in WRITES or fn==fx.GET:
        return
    if fn=="GetOppositeSide":
        expected=3-owner
    elif fn=="IsSideActive":
        expected=x[0]==owner
    elif fn=="GetCardsPlayedFromHandLastTurn":
        expected=state["previous"]
    elif fn=="GetCardFromID":
        expected=_unit(state,x[0])["id"]
    elif fn=="GetOperationKreditsSpentThisTurn":
        expected=state["spent"]
    elif fn=="GetLocationCardBySide":
        require(x[2] in (1,2), "unknown_hq_side")
        expected=[1 if x[2]==owner else 41]*2
    elif fn=="GetCardsOnBoardBySide":
        require(x[0] in (1,2) and x[1] is True and type(x[2]) is bool, "unconfirmed_board_side")
        expected=board(state,x[0])
    elif fn=="GetAllCardsOnBoard":
        require(x==[False,None], "unconfirmed_board_scope")
        expected=board(state,hq=True)
    elif fn=="Array_Get":
        require(type(x[1]) is int and 0<=x[1]<len(x[0]),"out_of_bounds")
        expected=x[0][x[1]]
    elif fn=="Array_Length":
        expected=len(x[0])
    elif fn in ("IsLocation","IsUnit","IsInfantry","IsTank","IsSameSideUnit","getTotalDefense","getAndDecryptKredit"):
        c=_unit(state,uid)
        kind=stats(state,data,uid)["kind"]
        if fn=="IsSameSideUnit":
            expected=kind!="hq" and x[0]==c["owner"]
        else:
            expected={"IsLocation":kind=="hq","IsUnit":kind!="hq","IsInfantry":kind=="infantry",
                      "IsTank":kind=="tank","getTotalDefense":c["defense"],"getAndDecryptKredit":c["cost"]}[fn]
    else:
        raise ValueError("unbound_read_"+fn)
    require(digest(item["result"])==digest(expected),"different_read_"+fn)


def _steps(row,data):
    programs=data["programs"]
    name=row["scene"]["name"]
    pg=programs[name]
    _frames(row,programs)
    frames=row["output_frames"]
    local={(c["pc"],c["fn"]):c for c in row["private_calls"]}
    calls={c["start"]:c for c in row["receipts"]}
    require(len(local)==len(row["private_calls"]) and len(calls)==len(row["receipts"])
            and dict(Counter("<local-ran:"+c["fn"]+">" for c in local.values()))==row["state_issues"]
            and not (Counter(c.split("(",1)[0] for c in row["calls"])-
                     Counter(c["fn"] for c in row["receipts"]+row["private_calls"])), "unknown_engine_issue")
    written=defaultdict(deque)
    for pin in row["outputs"]+row["missing"]:
        written[_slot_signature(pin)].append(pin)
    observed=set()
    for pos,marker in enumerate(row["trace"],1):
        frame=min((f for f in frames if f["start"]<pos<=f["end"]),key=lambda f:f["end"]-f["start"])
        require(marker["kind"]=="step" and frame["name"]==name and marker["source"]==frame["source"]==31,
                "foreign_dispatch")
        body=pg["locals"][frame["body"]] if frame["local"] else pg["steps"]
        step,=[s for s in body if s["i"]==s["bo"]==marker["pc"]]
        fn=marker["fn"]
        require(step.get("fn")==fn,"different_instruction")
        pins=step.get("outs",[])
        if fn in PRIVATE:
            nested=local.pop((step["i"],fn))
            child,=[f for f in frames if f["local"] and f["body"]==fn and f["start"]==pos]
            require(pos not in calls and nested["source"]==31 and nested["pos"]==child["end"]
                    and pg["local_inputs"][fn]==list(nested["inputs"])
                    and pg["local_outputs"][fn]==list(nested["outputs"]), "unconfirmed_local")
            results=list(nested["outputs"].values())
        elif fn in ENUM:
            preceding=calls[pos-1]
            field,literal=step["args"][:2]
            uid=preceding["result"]
            require(step["op"]=="math" and pos not in calls and preceding["fn"]=="Array_Get"
                    and len(pins)==1 and field["ctx"]["var"]==
                    next(s["outs"][0]["slot"] for s in body if s["i"]==row["trace"][pos-2]["pc"]),
                    "unconfirmed_comparison_subject")
            if fn=="EnumCompareFaction":
                require(literal==dict(int=1) and field["var"]=="faction","different_faction_code")
                results=[int(stats(row["before"],data,uid)["faction"]!="Germany")]
            else:
                require(literal==dict(int=7) and field["var"]=="location","different_front_code")
                results=[int(_unit(row["before"],uid)["zone"]!=7)]
        elif pos in calls:
            receipt=calls[pos]
            require(receipt["source"]==31 and receipt["end"]==pos and not receipt["consumed"]
                    and not receipt["cursor"],"nested_or_random")
            observed.add(pos)
            _read(receipt,row["after"] if frame["body"]=="MoveCards" or
                  (row["scene"]["stimulus"]=="undamaged" and receipt["fn"]=="GetCardsOnBoardBySide")
                  else row["before"],data)
            if fn!=receipt["fn"]:
                require(fn is None and receipt["fn"]=="Array_Length" and
                        step.get("src",{}).get("call")==receipt["fn"], "unbound_expression")
                continue
            results=receipt["result"] if len(pins)>1 else [receipt["result"]]
        else:
            require(fn is None, "missing_dispatch")
            continue
        require(not pins or len(pins)==len(results), "wrong_output_arity")
        for index,pin in enumerate(pins):
            out=written[31,step["i"],fn,pin["slot"],pin["param"]].popleft()
            if "value" not in out:
                require(fn in WRITES and results[index] is None, "unexplained_null")
                continue
            require(out["value"] is not None and digest(out["value"])==digest(out["result"])==digest(results[index]),
                    "different_written_value")
            if fn==fx.LOCAL:
                require(out["is_integer"] and not out["is_object"] and type(out["value"]) is int,"invalid_damage_type")
            if len(pins)>1:
                require(out["count"]==len(pins) and out["index"]==index and out["pos"]==pos,"wrong_tuple_order")
    require(not any(written.values()) and not local and observed==calls.keys(),"unmatched_dispatch")
    for event in row["variables"]:
        marker=row["trace"][event["pos"]-1]
        require(event["source"]==31 and marker["pc"]==event["pc"] and digest(event["result"])==digest(event["value"])
                and any(s["i"]==event["pc"] and s.get("dst")==event["slot"] and s.get("dst_scope")=="instance"
                        for body in [pg["steps"],*pg["locals"].values()] for s in body),"unbound_variable")


def eligibility(state,data,pred,uid):
    c=_unit(state,uid)
    owner=state["active"]
    unit=uid not in (1,41)
    own=c["owner"]==owner
    kind=stats(state,data,uid)["kind"]
    family=pred["family"]
    if family=="mobilize":
        if not any("Mobilize" in _unit(state,x)["words"] for x in board(state,owner)):
            return False,"has_friendly_mobilize","",None
        if c["defense"]>pred["cap"]:
            return False,"unit_with_x_or_less_defense",str(pred["cap"]),uid
    ok,reason={
        "unit_margin":(not own,"enemy"),
        "front_cost":(not unit,"hq"),
        "operation":(unit,"unit"),
        "prior_infantry":(unit and not own,"enemy_unit"),
        "hq_margin":(own and kind=="infantry","friendly_infantry"),
        "covert":(kind in {"infantry","tank"},"tank_or_infantry"),
        "mobilize":(unit,"unit"),
        "undamaged":(unit and c["defense"]==c["max_defense"],"undamaged_unit")
    }[family]
    return ok,"" if ok else reason,"",uid


def _admission(row,scene,data):
    state=row["before"]
    pred=data["predicates"][scene["name"]]
    receiver=scene["receiver"]
    short=state["credits"]<_unit(state,31)["cost"]
    def gate(uid):
        return eligibility(state,data,pred,uid)
    allowed,reason,_,_=gate(receiver)
    order=not pred["deployment"]
    scan=[]
    if not short and order:
        for uid in board(state,hq=True):
            scan.append(uid)
            if gate(uid)[0]:
                break
    legal=not short and (not order or gate(scan[-1])[0])
    admissible=allowed and legal
    actual=row["target_queries"]
    ids=[receiver]+scan*(2 if admissible or not legal else 1)
    require(short is (scene["pack"]=="short") and row["legal"] is legal and row["allowed"] is (allowed and not short)
            and row["acted"] is admissible and row["reason"]==("kredit 不足" if short else
                ("" if legal else "no_legal_play_target")) and row["rejected"]==(
                "play_from_hand_not_enough_kredits_to_target" if short else reason)
            and [q["target"] for q in actual]==ids and row["setup"]==actual[len(scan)]["pos"],
            "wrong_target_admission")
    local=[f for f in row["output_frames"] if f["body"]==fx.GATE]
    calls=[c for c in row["receipts"] if c["fn"]==fx.GET]
    pos=0
    for q,frame in zip(actual,local,strict=True):
        ok,why,param,uid=gate(q["target"])
        require(frame["start"]==pos and q["pos"]==frame["end"] and frame["local"] and
                q["source"]==31 and q["required"] and q["direct"] is (pos==0)
                and digest(q["outputs"])==digest(dict(canIt=ok,reason=why,reasonParam1=param,
                                                    reasonParam2="",targetedCard=uid)),"different_target_predicate")
        if uid is not None:
            c=calls.pop(0)
            require(pos<c["start"]<=q["pos"] and c["subject"]==31 and c["inputs"]==[31,None,None]
                    and digest(c["result"])==digest([True,uid]),"different_target_read")
        pos=q["pos"]
    require(not calls,"extra_target_read")
    return None if not scan else dict(targetOverride=None if legal else scan[-1])


def inspect(row,scene,data):
    require(digest(row["scene"])==digest(scene)==digest(dict(fx.scene(scene["name"],data,scene["pack"]),
                owner=scene["owner"],enabled=scene["enabled"])) and row["limit"]==9 and not any(row[k] for k in
                ("error","waiting","stop_further_actions","faults","variant_fallbacks","unimplemented_calls",
                 "unsupported_ops","truncated","reveals","checks","exiles","requested")), "incomplete_engine")
    _steps(row,data)
    override=_admission(row,scene,data)
    frames=[f for f in row["output_frames"] if not f["local"]]
    start=row["target_queries"][-1]["pos"]
    if not row["acted"]:
        require(not frames and not row["windows"] and not row["private_calls"] and len(row["trace"])==start
                and digest(row["before"])==digest(row["after"]) and len(row["history"])==row["actions"],
                "mutation_after_denial")
        return None,override
    window,=row["windows"]
    require(start==window["start"] and window["end"]==len(row["trace"]), "unbound_window")
    if scene["enabled"]:
        frame,=frames
        require(frame["body"]==fx.PLAY and frame["start"]==start and frame["end"]==window["end"]
                and row["trace"][start]["pc"]==data["predicates"][scene["name"]]["entry"],"different_callback")
    else:
        require(not frames and start==window["end"] and not row["private_calls"]
                and digest(window["before"])==digest(window["after"]), "unwithheld_control")
    return window,override


def repair(row,trials,data,helpers):
    if not row["applied"] and [m["fn"] for m in row["missing"]]==[fx.HIT]:
        # Zero damage is an early return. Validate the primary trace, no invented ApplyDamage call.
        hit,=[r for r in row["receipts"] if r["fn"]==fx.HIT]
        target=row["scene"]["receiver"]
        slot,=row["missing"]
        c=_unit(row["before"],target)
        require(helpers["damage"]["routine"]==51 and helpers["damage"]["result_pc"]==386 and
                helpers["damage"]["output_slot"]==slot["param"]==6 and hit["inputs"]==[target,0,31,False,False,False,None]
                and c["zone"] in (5,6,7) and c["defense"]==_unit(row["after"],target)["defense"]>0
                and row["diagnostics"]==["[!] DamageCard 返回 null，输出槽未写入"] and not row["evidence"]
                and len(trials)==3 and digest(trials[0])==digest(trials[1])==digest(trials[2]),"zero_return_changed")
        trial=trials[0]
        out,=[o for o in trial["outputs"] if _slot_signature(o)==_slot_signature(slot)]
        require(out["value"] is out["result"] is False and trial["evidence"]==[
                    dict(fn=fx.HIT,target=target,on_board=True,before=c["defense"],after=c["defense"],destroyed=False)]
                and not trial["diagnostics"] and not trial["missing"] and
                digest(dict(trial,evidence=[],outputs=[o for o in trial["outputs"] if o!=out],
                            missing=[slot],diagnostics=row["diagnostics"]))==digest(row),"invalid_zero_readback")
        return [dict(fn=fx.HIT,slot=slot["slot"],pc=slot["pc"],param=6,basis="inferred_zero_no_hit")]
    return standard_repair(row,trials,data,helpers)
