"""Use the existing independent query evaluator, then check callback-only consequences."""
from ..bytecode import require
from ..selection_contexts import audit, plans, receipts
from ..storage import digest
from ..turn_contexts.receipts import _static
from . import fixtures as fx, discard


def _permitted(row):
    require(not any(row[k] for k in ("error","stop_further_actions","step_limit_hits","faults","unsupported",
                                     "unresolved","diagnostics")) and not row["after"]["pending"]
            and not row["after"]["queued"] and not row["after"]["queue"], "unclosed_dispatch")
    hand=row["hand_trace"]
    require(row["steps"]==sum(q["count"] for q in row["choices"])+len(row["addresses"])+(hand["count"] if hand else 0)
            and row["programs_executed"]==len(row["choices"])+len(row["assignments"])+int(bool(hand and row["played"]))
                +int(row["scene"]["enabled"])*len(row["windows"]), "unexpected_callback")


def _patches(raw,low,high,program,proofs,helpers):
    require(not raw["patches"] and not raw["pins"],"preexisting_response_override")
    missing=sorted({f"{o['fn']}@{o['pc']}" for o in low["pins"]})
    require(missing==raw["missing"] and (high is None or not high["missing"]) and not low["missing"],"unresolved_return")
    applied=[]
    for i,probe in enumerate((low,high) if high is not None else (low,)):
        normalized=dict(probe,scene=dict(probe["scene"],variant="original"),patches=[],pins=[],missing=missing)
        require(digest(normalized)==digest(raw),"observed_return_used")
        require(len(probe["pins"])==len(missing),"incorrect_patched_count")
        for pin,event in zip(probe["pins"],probe["patches"],strict=True):
            fn=pin["fn"]
            site,=[s for s in program["steps"] if s.get("fn")==fn and s["i"]==s["bo"]==pin["pc"]]
            out,=site["outs"]
            require(pin["source"]==event["source"]==31 and pin["matched"] and event["fn"]==fn and
                    out["slot"]==pin["slot"] and any(s["pc"]==pin["pc"] and s["fn"]==fn for s in raw["addresses"]),
                    "unverified_write")
            if fn==discard.REQUEST:
                require(helpers["selection_output"] and out["param"]==1 and type(pin["stored"]) is int
                        and pin["stored"]==0 and event==dict(fn=fn,source=31,original_null=True,before=0,
                                                            after=1,value=0), "unconfirmed_hand_request")
                kind="deferred_request"
            elif fn=="JSON_SetBool":
                require(helpers["counter_outputs"] and out["param"]==3 and event["target"]==31
                        and event["typed"] and event["key"]==site["args"][1]["str"]
                        and pin["stored"] is event["value"] is site["args"][2]["bool"] is True,"unbound_counter")
                kind="typed_counter_readback"
            else:
                require(high is not None and fn in {"ChangeKreditCost","MoveCardToTopOfOwnersDeck"},"unknown_missing_return")
                kind=_static(dict(pin,param=out["param"]),program,proofs,helpers)
                expected=i if kind=="num" else bool(i)
                require(kind in ("num","bool") and event["original_null"] and
                        digest(event["forced"])==digest(pin["stored"])==digest(expected),"unconfirmed_trial_output")
            if not i:
                applied.append(dict(fn=fn,pc=pin["pc"],param=out["param"],slot=pin["slot"],basis=kind))
    return applied


def _address(row,pg,entry):
    known={s["i"]:s.get("fn") for s in pg["steps"]}
    trace=row["addresses"]
    require([v["pos"] for v in trace]==sorted({v["pos"] for v in trace}) and all(
        a["source"]==31 and (a["pc"] in (-1000000,-999999) or a["pc"] in known and known[a["pc"]]==a["fn"])
        for a in trace),"unknown_response_address")
    if not row["played"]:
        require(not trace and not row["windows"],"trace_on_refusal")
        return
    offset=0
    for w in row["windows"]:
        play=[x["pc"] for x in trace if offset<x["pos"]<=w["start"] and x["pc"]>=0]
        require(play and play[0]==pg["entrypoints"][fx.PLAY] and play.count(entry["pc"])==1,
                "wrong_selection_entry")
        callback=[x["pc"] for x in trace if w["start"]<x["pos"]<=w["end"]]
        if row["scene"]["enabled"]:
            if row["scene"]["hand"]:
                require(len(callback)+row["hand_trace"]["count"]==w["end"]-w["start"] and
                        all(p<0 for p in callback),"wrong_discard_window")
            else:
                require(len(callback)==w["end"]-w["start"] and
                        next(p for p in callback if p>=0)==entry["entry"],"wrong_reply_entry")
        else:
            require(not callback and w["end"]==w["start"] and digest(w["before"])==digest(w["after"]),
                    "withheld_callback_ran")
        offset=w["end"]
    require(offset==row["steps"],"trailing_dispatch")


def _control(row,shape,source,replay):
    trial=row["scene"]
    state=receipts.initial(trial,row,replay.pool)
    price,moves=receipts.play(trial,row,replay.pool,state)
    trial=dict(trial,picks=trial["picks"][:1])
    queries=replay.audit(trial,shape,row,state)
    records=receipts.selected(trial,shape,row,replay.pool,queries,state)
    count=receipts.callbacks(trial,shape,source,row,records,state)
    require(len(queries)==count==len(records)==len(row["windows"])==len(row["creations"])
            and row["moves"]==moves and digest(row["after"])==digest(state)
            and not (row["patches"] or row["pins"] or row["missing"] or row["seen"])
            and all(v["method"] in ("GetMainNationForSide","JSON_GetBool") for v in row["events"]),
            "withheld_state_not_accounted_for")
    return price,records


def _compact(query,scene):
    return dict(count=query["count"],pool_sha256=query["candidate_sha256"],ordered_sha256=query["ordered_sha256"],
                offered=[q["name"] for q in query["offered"]],cursor=query["cursor"],end_cursor=query["end_cursor"],
                end_seed=query["end_seed"],steps=query["steps"],pc_sha256=query["pc_sha256"],
                scopes=query["template_reads"],tag_calls=query["tag_calls"],unknown=query["unconfirmed_tags"],
                stress=scene["stress"])


def evaluate(trial,arms,repeated,data,helpers,index):
    name=trial["id"]
    primary,control,low,high=arms[:4]
    planned=[dict(trial,enabled=enabled,variant=variant) for enabled,variant in
             [(True,"original"),(False,"original"),(True,"low"),(True,"high")]]
    if trial["hand"]:
        planned.append(dict(trial,enabled=False,variant="low"))
    require(digest(arms)==digest(repeated) and [r["scene"] for r in arms]==planned,"changed_reply_replay")
    pg=data["programs"][name]
    for row in (primary,control):
        _permitted(row)
        _address(row,pg,data["predicates"][name])
    patches=_patches(primary,low,high,pg,data["proofs"].get(name,[]),helpers)
    if trial["hand"]:
        require(_patches(control,arms[4],None,pg,[],helpers)==patches,"different_control_request")
        return discard.evaluate(trial,primary,control,data,index,patches)
    replay=data["replays"][index]
    shape=data["shapes"][name]
    group=replay.groups[name]
    origin=audit.path(primary["scene"],shape,replay,primary,repeated[0],data["issues"])
    require(origin["matched"],"active_"+"/".join(origin["issues"]))
    price,base=_control(control,shape,pg,replay)
    require(price==origin["payment"] and len(primary["triggers"])==len(primary["windows"])==len(origin["records"])
            and digest(primary["before"])==digest(control["before"])
            and all(digest(primary[k][:1])==digest(control[k]) for k in
                    ("choices","pools","shuffles","assignments","offers","creations","developed")),
            "different_development")
    queries=[_compact(q,plans.group_scene(group,trial,i>0)) for i,q in enumerate(origin["queries"])]
    issues={r for gaps in origin["dependencies"].values() for r in gaps}
    if any(q["unknown"] for q in queries):
        issues.add("unknown_gameplay_tag")
    if primary["played"]:
        first=primary["windows"][0]
        ordinary=control["windows"][0]
        require(first["start"]==ordinary["start"] and digest(first["before"])==digest(ordinary["before"])
                and len(base)==1 and base[0]["created_id"]==origin["records"][0]["created_id"]==7001,
                "different_callback_boundary")
        if shape.loop:
            require(len(primary["windows"])==2 and first["after"]["queue"]==[31]
                    and first["before"]["queue"]==[] and primary["windows"][1]["before"]["queue"]==[]
                    and origin["records"][1]["created_id"]==7002,"unbound_secondary_offer")
        elif shape.deck:
            require(origin["records"][0]["final_cost"]==0 and
                    origin["records"][0]["final_location"]==trial["owner"],"not_inserted_in_deck")
        else:
            rec=origin["records"][0]
            require(rec["final_operation"]==max(0,rec["base_operation"]-1)
                    and rec["final_cost"]==max(0,rec["base_cost"]-1),"wrong_discount")
        require(digest(first["before"])!=digest(first["after"]) and
                digest(primary["after"])!=digest(control["after"]),"no_attributed_response")
    else:
        require(not (base or queries or origin["records"] or patches)
                and trial["mode"]=="insufficient" and primary["reason"]=="kredit 不足"
                and digest(primary["before"])==digest(primary["after"])==digest(control["after"]),
                "unverified_shortfall")
    return dict(cost=price["paid"],after_sha256=digest(primary["after"]),withheld_sha256=digest(control["after"]),
                windows=[dict(start=w["start"],end=w["end"],before=digest(w["before"]),after=digest(w["after"]))
                         for w in primary["windows"]],choices=queries,selected=origin["records"],
                effects=origin["effects"],issues=sorted(issues),dependencies=origin["dependencies"],
                warnings=origin["warnings"],missing=primary["missing"],patches=patches,steps=primary["steps"])
