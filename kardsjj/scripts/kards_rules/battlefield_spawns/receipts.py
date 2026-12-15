"""Bind current instruction offsets and target admission to observed typed VM writes."""
from collections import Counter,defaultdict,deque

from ..bytecode import require
from ..outputs import _uses
from ..storage import digest
from ..turn_contexts.receipts import _static
from ..veteran_contexts.verification import _frames,_slot_signature,_unit
from . import fixtures as fx
from .declarations import SPAWN,CIPHER


READ={"Array_Get","Array_Length","GetLocationCardBySide","GetCardsOnBoardBySide","GetAllUnitsOnBoard",
      "GetCardsInSupportLineBySide","GetCardFromID","GetCustomName2Attributes","IsLocatedOnBoard",
      "IsSideActive","GetTurnNumber","GetOppositeSide","GetTargetedCard","IsGroundUnit","IsUnit","getTotalAttack"}
ENUM={"EnumCompareFaction","EnumCompareSide","EnumCompareCardLocation"}
STORE={"JSON_SetBool","JSON_SetString","JSON_SetInt"}
WRITE={SPAWN,CIPHER,"GiveGuard","GiveShock","ChangeAttack","ChangeDefense","SetCountdown",
       "RemoveCardFromBoard","PersistCustomFields","AddToBattleLog","JSON_Clear",
       "JSON_GetBool","JSON_GetString","JSON_GetInt"}|STORE


def _admission(row,scene,pred):
    denied=scene["pack"] in ("short","invalid")
    reason="kredit 不足" if scene["pack"]=="short" else "no_legal_play_target" if denied else ""
    require(row["acted"] is row["legal"] is (not denied)
            and row["reason"]==(reason if pred["paid"] else None),"different_admission")
    queries=row["target_queries"]
    frames=[f for f in row["output_frames"] if f["local"]]
    if not pred["target"]:
        require(not frames and not queries and row["allowed"] is row["rejected"] is None,"unknown_target")
        return
    direct=queries[0]
    require(direct["target"]==scene["receiver"] and row["allowed"] is (not denied)
            and row["rejected"]==("play_from_hand_not_enough_kredits_to_target" if scene["pack"]=="short"
                                  else direct["outputs"]["reason"]),"target_rejection_inconsistent")
    seen=None
    for i,(q,f) in enumerate(zip(queries,frames,strict=True)):
        uid=q["target"]
        unit=_unit(row["initial"],uid)
        valid=uid==22
        parameter=""
        if pred["family"]=="stored_id":
            valid=valid and unit["attack"]<=pred["limit"]
            code="enemy_unit_with_x_or_less_attack"
            parameter=str(pred["limit"])
        elif pred["family"]=="stored_name":
            code="german_unit"
            if valid:
                stat=_template_stats(row,uid)
                valid=stat["faction"]=="Germany" and stat["kind"]=="infantry"
        else:
            code="unit"
        require(q["source"]==f["source"]==31 and uid in (1,22,41) and q["direct"] is (i==0)
                and q["required"] and f["body"]=="CanPlayFromHand" and q["pos"]==f["end"]
                and q["outputs"]==dict(canIt=valid,reason="" if valid else code,reasonParam1="" if valid else parameter,
                                       reasonParam2="",targetedCard=uid),"unconfirmed_target_query")
        calls=[c for c in row["receipts"] if f["start"]<c["start"]<=f["end"]]
        require(calls[0]["fn"]=="GetTargetedCard" and calls[0]["result"]==[True,uid] and
                all(c["subject"]==uid for c in calls[1:]),"different_target_reference")
        if i:
            seen=uid
    if not denied:
        require(seen==scene["receiver"]==22 and direct["outputs"]["canIt"],"different_paid_target")


def _template_stats(row,uid):
    name=_unit(row["initial"],uid)["name"]
    spec,=[p for p in row["templates"] if p["id"]==name]
    return spec


def _enum(row,step,frame):
    fn=step["fn"]
    left,right,_=step["args"]
    if fn=="EnumCompareFaction":
        q,=[q for q in row["target_queries"] if q["pos"]==frame["end"]]
        require(left["var"]=="faction" and right==dict(int=1),"unbound_faction")
        return int(q["target"] in (1,41) or _template_stats(row,q["target"])["faction"]!="Germany")
    if fn=="EnumCompareSide":
        require(left["var"]=="side" and right==dict(var="side",scope="instance"),"unbound_side")
        return int(_unit(row["initial"],42)["owner"]!=row["scene"]["owner"])
    require(left["var"]=="K2Node_Event_goingToLocation","unknown_zone_read")
    return int(_unit(row["after"],31)["zone"]!=right["int"])


def _read(row,item):
    scene=row["scene"]
    owner=scene["owner"]
    fn,x,subject=item["fn"],item["inputs"],item["subject"]
    if fn=="Array_Length":
        require(x[0] in ([],[1],[1,7001],[7001],[42,7001]),"unknown_array")
        result=len(x[0])
    elif fn=="Array_Get":
        require(x[0] in ([7001],[42,7001]) and 0<=x[1]<len(x[0]),"unknown_array_item")
        result=x[0][x[1]]
    elif fn=="GetCardsInSupportLineBySide":
        require(x==[owner,False,True,None],"wrong_support_filter")
        result=[1]+[c["result"] for c in row["checks"] if c["end"]<item["start"]]
    elif fn=="GetAllUnitsOnBoard":
        require(x==[False,None],"unknown_board_filter")
        result=[42,7001]
    elif fn=="GetCardsOnBoardBySide":
        require(x==[owner,True,False,None],"unknown_side_filter")
        result=[7001]
    elif fn=="GetLocationCardBySide":
        require(x==[None,None,owner],"unknown_hq")
        result=[1,1]
    elif fn=="GetCustomName2Attributes":
        result=[]
    elif fn=="GetCardFromID":
        result=42 if scene["event"]==fx.CONVERT else 22
        require(x==[result,None],"wrong_lookup")
    elif fn=="GetOppositeSide":
        result=3-owner
    elif fn=="IsSideActive":
        active=next(w["before"]["active"] for w in row["windows"] if w["start"]<item["start"]<=w["end"])
        require(x==[owner if scene["event"]==fx.END else 3-owner,None],"unexpected_turn_side")
        result=x[0]==active
    elif fn=="GetTurnNumber":
        result=8
    elif fn=="IsLocatedOnBoard":
        result=_unit(row["after"],subject or item["source"])["zone"] in (5,6,7)
    elif fn in ("IsUnit","IsGroundUnit"):
        result=subject==22 and _template_stats(row,subject)["kind"]=="infantry"
    elif fn=="getTotalAttack":
        result=_unit(row["initial"],subject)["attack"]
    elif fn=="GetTargetedCard":
        require(x==[31,None,None],"wrong_target_source")
        return
    else:
        raise ValueError("unverified_read_"+fn)
    require(digest(result)==digest(item["result"]),"different_read_"+fn)


def inspect(row,scene,data):
    n=scene["name"]
    expected=fx.scene(n,data,scene["pack"])
    require(digest(row["scene"])==digest(scene)==digest(dict(expected,owner=scene["owner"],enabled=scene["enabled"]))
            and row["limit"]==9 and not any(row[k] for k in ("error","waiting","stop_further_actions","faults",
            "unimplemented_calls","unsupported_ops","variant_fallbacks","truncated","reveals","applied","exiles",
            "private_calls")),"incomplete_engine")
    require(not row["state_issues"],"unresolved_dispatch:"+",".join(sorted(row["state_issues"])))
    pg=data["staged"]
    _frames(row,pg)
    _admission(row,scene,data["predicates"][n])
    calls={r["start"]:r for r in row["receipts"]}
    require(len(calls)==len(row["receipts"]) and not (Counter(c.split("(",1)[0] for c in row["calls"])
            -Counter(c["fn"] for c in calls.values())),"unknown_invocation")
    if 0 in calls:
        outer=calls.pop(0)
        want=("ConvertCard",[[22],42,scene["witness"],0,False,None],[7001]) if scene["event"]==fx.CONVERT \
            else ("MoveUnitFromBoardToOwnersHand",[31,42],None)
        require((outer["fn"],outer["inputs"],outer["result"])==want and outer["source"]==42 and
                not outer["consumed"] and outer["end"]==len(row["trace"]),"unknown_setup_action")
    else:
        require(scene["event"]!=fx.CONVERT and (scene["event"]!=fx.LEAVE or scene["mode"]=="destroy"),
                "setup_action_missing")
    outputs=defaultdict(deque)
    for out in row["outputs"]+row["missing"]:
        outputs[_slot_signature(out)].append(out)
    for pos,m in enumerate(row["trace"],1):
        if m["kind"]!="step":
            require(m["kind"]=="event","unknown_trace_event")
            continue
        frame=min((f for f in row["output_frames"] if f["start"]<pos<=f["end"]),key=lambda f:f["end"]-f["start"])
        uid=frame["source"]
        require(uid==m["source"] and _unit(row["after"],uid)["name"]==frame["name"],"foreign_card")
        program=pg[frame["name"]]
        body=program["locals"][frame["body"]] if frame["local"] else program["steps"]
        step,=[s for s in body if s["bo"]==s["i"]==m["pc"]]
        fn=m["fn"]
        require(step.get("fn")==fn,"changed_instruction")
        pins=step.get("outs",[])
        if fn in ENUM:
            require(pos not in calls and step["op"]=="math" and len(pins)==1,"unknown_enum_call")
            results=[_enum(row,step,frame)]
        elif pos in calls:
            item=calls.pop(pos)
            actual=item["fn"]
            require(uid==item["source"] and actual in READ|WRITE and pos<=item["end"]<=frame["end"]
                    and (actual in (CIPHER,SPAWN) or item["end"]==pos)
                    and item["consumed"]==int(actual==CIPHER and scene["pack"]=="intel"),
                    "unexpected_dispatch_"+actual)
            if actual in READ:
                _read(row,item)
            if actual!=fn:
                require(not fn and actual=="Array_Length" and step["src"]["call"]==actual,"unbound_expression")
                continue
            results=item["result"] if len(pins)>1 else [item["result"]]
        else:
            require(not fn,"missing_dispatch")
            continue
        if pins:
            require(len(results)==len(pins),"wrong_output_count")
        for i,pin in enumerate(pins):
            saved=outputs[uid,step["i"],fn,pin["slot"],pin["param"]].popleft()
            if "value" not in saved:
                require(fn in WRITE and results[i] is None,"unknown_missing_output")
                continue
            require(results[i] is not None and digest(results[i])==digest(saved["result"])==digest(saved["value"]),
                    "wrong_output_value")
            if len(pins)>1:
                require(saved["index"]==i and saved["count"]==len(pins) and saved["pos"]==pos,"wrong_tuple")
            if fn==SPAWN:
                require(pin["param"]==10 and type(saved["value"]) is int and saved["is_integer"]
                        and not saved["is_object"],"object_in_numeric_slot")
    require(not calls and not any(outputs.values()),"unmatched_call_or_output")
    for v in row["variables"]:
        m=row["trace"][v["pos"]-1]
        require(m["source"]==v["source"]==31 and m["pc"]==v["pc"] and digest(v["value"])==digest(v["result"])
                and any(s["i"]==m["pc"] and s.get("dst")==v["slot"] and s["dst_scope"]=="instance"
                        for s in pg[n]["steps"]),"unknown_instance_write")


def repair(row,trials,data,helpers):
    missing=row["missing"]
    require(row["diagnostics"]==[f"[!] {m['fn']} 返回 null，输出槽未写入" for m in missing],
            "unknown_warning")
    timed=[o for o in row["outputs"] if o["fn"]=="SetCountdown"]
    if not missing and not timed:
        require(not trials,"unexpected_trials")
        return []
    require(len(trials)==3 and digest(trials[0])==digest(trials[2]),"incomplete_return_trials")
    n=row["scene"]["name"]
    pins={_slot_signature(m) for m in missing}
    proof=[]
    for value,t in zip((False,True),trials[:2],strict=True):
        extra=[o for o in t["outputs"] if _slot_signature(o) in pins]
        old=[o for o in t["outputs"] if _slot_signature(o) not in pins]
        events=[e for e in t["evidence"] if e["fn"] not in (SPAWN,"SetCountdown")]
        if timed:
            orig,=timed
            ev,=[e for e in t["evidence"] if e["fn"]=="SetCountdown"]
            out,=[o for o in old if o["fn"]=="SetCountdown"]
            meta=helpers["helpers"]["SetCountdown"]
            turns=data["predicates"][n]["turns"]
            require(meta["routine"]==271 and meta["literal_writes"]==[False] and meta["write_pcs"]==[114]
                    and orig["param"]==2 and orig["value"] is True and Counter(_uses(data["staged"][n]))[orig["slot"]]==1
                    and ev==dict(fn="SetCountdown",id=7001,source=31,prior=True,turns=turns,readback=turns,value=value)
                    and digest(out)==digest(dict(orig,value=value,result=value)),"unconfirmed_countdown_output")
            old[old.index(out)]=orig
            if not value:
                proof.append(dict(fn="SetCountdown",pc=orig["pc"],slot=orig["slot"],basis="disagrees_unread_dual",
                                  original=True,current_literal=False,verified=False))
        same=dict(t,outputs=old,diagnostics=row["diagnostics"],missing=missing,
                  evidence=[e for e in t["evidence"] if e["fn"]==SPAWN])
        require(not t["missing"] and not t["diagnostics"] and digest(same)==digest(row),
                "output_changes_execution")
        for miss,ev,out in zip(missing,events,extra,strict=True):
            source=_unit(row["after"],miss["source"])["name"]
            fn=miss["fn"]
            require(fn==ev["fn"] and _slot_signature(out)==_slot_signature(miss),"different_missing_slot")
            basis="unread_dual"
            if fn in STORE:
                meta=helpers["helpers"][fn]
                want=True
                call,=[c for c in row["receipts"] if c["source"]==miss["source"] and c["fn"]==fn
                       and row["trace"][c["start"]-1]["pc"]==miss["pc"]]
                require(helpers["counter_outputs"] and helpers["string_output"] and
                        meta["literal_writes"]==[True] and meta["write_pcs"]==[163] and
                        meta["output_slot"]==miss["param"]==3 and ev["typed"] and ev["written"]
                        and ev["target"]==31 and digest(ev["value"])==digest(call["inputs"][2]),
                        "unconfirmed_stored_value")
                basis="literal_and_field_readback"
            else:
                if fn==CIPHER:
                    site,=[s for s in data["sites"][source] if s["fn"]==fn and s["pc"]==miss["pc"]]
                    require(site["slot"]==miss["slot"] and site["uses"]==1 and site["numeric"],"read_cipher_slot")
                    kind="num"
                else:
                    kind=_static(miss,data["staged"][source],data["proofs"][source],helpers)
                want=int(value) if kind=="num" else value
                require(ev["original_null"] and ev["during_play"] and ev["source"]==miss["source"]
                        and digest(ev["forced"])==digest(want),"incorrect_perturbation")
            require(digest(out["result"])==digest(out["value"])==digest(want),"altered_slot")
            if not value:
                proof.append(dict(miss,basis=basis,verified=False))
    return proof
