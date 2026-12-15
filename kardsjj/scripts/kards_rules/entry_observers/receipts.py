"""Audit each callback and every native return. The disabled arm still runs other cards."""
from collections import Counter,defaultdict,deque

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.receipts import _static
from ..veteran_contexts.verification import _frames,_slot_signature,_unit
from . import fixtures as fx


def _signals(scene,pred):
    actor=scene["dealer"]
    if scene["event"]==fx.ENTER:
        yield fx.ENTER,actor,actor,[1]
        if pred["family"]=="low_cap":
            yield fx.PLAY,actor,None,None
        elif pred["family"]=="companion" and not scene["pack"].endswith(":different"):
            yield fx.OTHER,22,actor,[actor,1]
    elif scene["event"]==fx.OTHER:
        if pred["family"]=="companion" and not scene["pack"].endswith(":different"):
            yield fx.ENTER,actor,actor,[1]
        yield fx.OTHER,31,actor,[actor,1]
    else:
        yield fx.OBSERVE,31,actor,[actor]


def _sequence(row,pred):
    scene=row["scene"]
    frames=deque(row["output_frames"])
    windows=deque(row["windows"])
    start=0
    plan=[]
    for name,source,subject,args in _signals(scene,pred) if row["acted"] else []:
        if args is not None:
            require(row["trace"][start]==dict(kind="event",source=source,target=subject,name=name,args=args),
                    "wrong_subject_or_method")
            start+=1
        enabled=source!=31 or scene["enabled"]
        if scene["mode"]=="split" and name==fx.PLAY:
            enabled=not enabled
        end=start
        if enabled:
            frame=frames.popleft()
            require(frame["body"]==name and frame["source"]==source and frame["subject"]==subject and
                    not frame["local"] and frame["start"]==start,"wrong_entry")
            end=frame["end"]
        w=None
        if source==31:
            w=windows.popleft()
            require((w["name"],w["start"],w["end"])==(name,start,end)
                    and (enabled or digest(w["before"])==digest(w["after"])),"wrong_window")
        plan.append(dict(source=source,event=name,enabled=enabled,window=w,start=start,end=end))
        start=end
    require(not frames and not windows and start==len(row["trace"]),"additional_events")
    return plan


def board(scene):
    return [e["id"] for e in scene["entities"] if e["zone"] in ("support","front") or e["id"]==scene["dealer"]]


def _read(row,item,data):
    uid=item["subject"]
    fn,x=item["fn"],item["inputs"]
    state=row["before"]
    side=state["active"]
    if fn=="GetAllUnitsOnBoard":
        require(x==[False,None],"different_board_filter")
        expected=board(row["scene"])
    elif fn=="Array_Get":
        require(type(x[1]) is int and 0<=x[1]<len(x[0]) and x[0]==board(row["scene"]),"invalid_unit_index")
        expected=x[0][x[1]]
    elif fn=="Array_Length":
        require(x[0]==board(row["scene"]),"different_array")
        expected=len(x[0])
    elif fn=="Array_Add":
        require(x[1] in board(row["scene"]) and x[1] not in x[0],"unknown_suppression_subject")
        expected=len(x[0])
    elif fn=="IsLocatedOnBoard":
        expected=(uid or item["source"]) in board(row["scene"])
    elif fn=="IsVeteran":
        require(x==[False,None],"unknown_veteran_input")
        expected=False
    elif fn=="GetMaxKreditsBySide":
        require(x==[side,None],"wrong_cap_owner")
        expected=state["max"]
    elif fn=="IsTank":
        expected=data["definitions"][_unit(state,uid)["name"]]["stats"]["kind"]=="tank"
    elif fn=="GetLocationCardBySide":
        require(x==[None,None,side],"wrong_location_owner")
        expected=[1,1]
    elif fn=="HasCustomAbilityFromCard":
        require(uid==1 and x==[row["scene"]["tag"],31,None],"wrong_tag_lookup")
        expected=31 in _unit(state,uid)["abilities"].get(x[0],[])
    elif fn in fx.EFFECTS:
        return
    else:
        raise ValueError("unverified_read_"+fn)
    require(digest(item["result"])==digest(expected),"different_read_"+fn)


def _instructions(row,data):
    _frames(row,data["programs"])
    lookup={r["start"]:r for r in row["receipts"]}
    observed=set()
    require(len(lookup)==len(row["receipts"]) and not (
            Counter(c.split("(",1)[0] for c in row["calls"])-Counter(c["fn"] for c in lookup.values())),
            "unknown_dispatch")
    outputs=defaultdict(deque)
    for o in row["outputs"]+row["missing"]:
        outputs[_slot_signature(o)].append(o)
    results=[]
    for pos,m in enumerate(row["trace"],1):
        if m["kind"]!="step":
            require(m["kind"] in ("upgrade","result","event"),"unknown_trace_item")
            continue
        frame,=[f for f in row["output_frames"] if f["start"]<pos<=f["end"]]
        uid=frame["source"]
        require(m["source"]==uid and _unit(row["after"],uid)["name"]==frame["name"],"wrong_program")
        pg=data["programs"][frame["name"]]
        step,=[s for s in pg["steps"] if s["bo"]==s["i"]==m["pc"]]
        fn=m["fn"]
        require(fn==step.get("fn"),"different_opcode")
        pins=step.get("outs",[])
        if fn=="EnumCompareSide":
            obj=lookup[pos-1]
            field,side,_=step["args"]
            require(obj["fn"]=="Array_Get" and field["var"]=="side" and side==fx.SIDE and
                    field["ctx"]["var"]==next(s["outs"][0]["slot"] for s in pg["steps"] if
                        s["i"]==row["trace"][pos-2]["pc"]) and step["op"]=="math","wrong_comparison")
            results_at_pin=[int(_unit(row["before"],obj["result"])["owner"]!=_unit(row["before"],uid)["owner"])]
        elif pos in lookup:
            c=lookup[pos]
            observed.add(pos)
            require(c["source"]==uid and c["end"]==pos+int(c["fn"]==fx.MAKE and
                    pos<len(row["trace"]) and row["trace"][pos]["kind"]=="upgrade")
                    and not c["consumed"] and not c["cursor"],"unexpected_native_path")
            _read(row,c,data)
            if fn!=c["fn"]:
                require(not fn and c["fn"] in ("Array_Length","Array_Add")
                        and step.get("src",{}).get("call")==c["fn"],"unbound_expression")
                continue
            if fn=="IsVeteran":
                results.append(dict(kind="result",source=uid,receiver=c["subject"],fn=fn,
                                    pc=step["i"],value=False,slot=False))
            results_at_pin=c["result"] if len(pins)>1 else [c["result"]]
        else:
            require(not fn,"missing_dispatch")
            continue
        require(len(pins)==len(results_at_pin),"unbound_output_arity")
        for i,pin in enumerate(pins):
            item=outputs[uid,step["i"],fn,pin["slot"],pin["param"]].popleft()
            if "value" not in item:
                require(fn in fx.EFFECTS and results_at_pin[i] is None,"unknown_missing_write")
                continue
            require(item["value"] is not None and digest(item["value"])==digest(item["result"])==
                    digest(results_at_pin[i]),"incorrect_output_slot")
            if len(pins)>1:
                require(item["count"]==len(pins) and item["index"]==i and item["pos"]==pos,"wrong_tuple")
            if fn=="Array_Get":
                require(item["is_object"] and not item["is_integer"],"unknown_array_member")
    require([m for m in row["trace"] if m["kind"]=="result"]==results and not any(outputs.values())
            and observed==lookup.keys(),"unmatched_output_or_call")
    for item in row["variables"]:
        marker=row["trace"][item["pos"]-1]
        name=_unit(row["before"],item["source"])["name"]
        require(item["source"]==marker["source"] and item["pc"]==marker["pc"] and
                digest(item["value"])==digest(item["result"]) and any(s["i"]==marker["pc"]
                and s.get("dst")==item["slot"] and s.get("dst_scope")=="instance"
                for s in data["programs"][name]["steps"]),"wrong_variable_receipt")


def inspect(row,scene,data):
    expected=fx.scene(scene["name"],data,scene["pack"])
    require(scene["mode"]==expected["mode"] or (expected["mode"]=="joint" and scene["mode"]=="split"),
            "unknown_observer_control")
    require(digest(row["scene"])==digest(scene)==digest(dict(expected,owner=scene["owner"],
            mode=scene["mode"],enabled=scene["enabled"])) and row["limit"]==9 and not any(row[k] for k in
            ("error","waiting","stop_further_actions","faults","unimplemented_calls","unsupported_ops",
             "variant_fallbacks","truncated","reveals","applied","requested","checks","exiles","setup","created",
             "private_calls","target_queries","state_issues","evidence")) and row["allowed"] is row["rejected"] is None,
            "incomplete_engine")
    denied=scene["pack"].endswith(":short")
    require(row["acted"] is row["legal"] is (not denied) and row["reason"]==("kredit 不足" if denied else ""),
            "wrong_play_admission")
    plan=_sequence(row,data["predicates"][scene["name"]])
    _instructions(row,data)
    return plan


def repair(row,trials,data,helpers):
    missing=row["missing"]
    require(row["diagnostics"]==[f"[!] {m['fn']} 返回 null，输出槽未写入" for m in missing],
            "unknown_warning")
    if not missing:
        require(all(digest(t)==digest(row) for t in trials),"untouched_trial_changed")
        return []
    require(len(trials)==3 and digest(trials[0])==digest(trials[2]),"incomplete_output_trials")
    pins={_slot_signature(s) for s in missing}
    proof=[]
    for value,t in zip((False,True),trials[:2],strict=True):
        extra=[o for o in t["outputs"] if _slot_signature(o) in pins]
        old=[o for o in t["outputs"] if _slot_signature(o) not in pins]
        require(not t["diagnostics"] and not t["missing"] and
                digest(dict(t,outputs=old,diagnostics=row["diagnostics"],missing=missing,evidence=[]))==digest(row),
                "return_changes_outcome")
        for m,ev,out in zip(missing,t["evidence"],extra,strict=True):
            name=_unit(row["before"],m["source"])["name"]
            kind=_static(m,data["programs"][name],data["proofs"][name],helpers)
            target=int(value) if kind=="num" else value
            require(m["fn"]==ev["fn"] and m["source"]==ev["source"] and ev["during_play"] and
                    ev["original_null"] and _slot_signature(m)==_slot_signature(out)
                    and digest(target)==digest(ev["forced"])==digest(out["result"])==digest(out["value"]),
                    "unknown_or_changed_scalar")
            if not value:
                proof.append(dict(m,kind=kind,basis="unread_dual"))
    return proof
