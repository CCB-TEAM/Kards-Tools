"""Audit caller frames, request outputs and the separation between enqueue and reply."""
from collections import Counter, defaultdict, deque

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.receipts import _static, repair as shared_repair
from ..veteran_contexts.verification import _frames, _slot_signature, _unit
from . import fixtures as fx


READ = {"GetDeckByside","GetAllCards","GetCardsInHandBySide","GetOppositeSide","GetCardFromID",
        "GetAllUnitsOnBoard","GetTargetedCard","getTotalAttack","IsUnit","IsAirUnit","getTotalKreditCost",
        "getHasGameplayTag","IsLocatedInHand","IsLocatedInDeck","IsLocatedOnBoard","JSON_GetInt","JSON_GetBool"}
ARRAYS = {"Array_Get","Array_Clear","Array_Length","Array_Add"}
LOCAL = "CheckAndApplyKreditBuff"
NESTED = {fx.HAND,fx.OFFER,fx.BOARD}
WRITE = {"SetCardSeen","DiscardCardFromHand","DrawCardsFromDeckBySide","JSON_SetInt","JSON_SetBool",
         "AddToTriggerQueue","PersistCustomFields","DestroyCard","LoseKreditSlot","ChangeKreditCost"}


def _steps(row, data):
    programs=data["staged"]
    _frames(row,programs)
    frames=row["output_frames"]
    lookup={r["start"]:r for r in row["receipts"]}
    private={p["pos"]:p for p in row["private_calls"]}
    require(len(private)==len(row["private_calls"]) and len(lookup)==len(row["receipts"]), "duplicate_dispatch")
    require(not (Counter(c.split("(",1)[0] for c in row["calls"]) -
                 Counter(r["fn"] for r in row["receipts"] + row["private_calls"])), "unknown_invocation")
    require(row["state_issues"]==({"<local-ran:"+LOCAL+">":len(private)} if private else {}),
            "unknown_engine_issue")
    written=defaultdict(deque)
    for out in row["outputs"]+row["missing"]:
        written[_slot_signature(out)].append(out)
    for pos, marker in enumerate(row["trace"],1):
        if marker["kind"]!="step":
            require(marker["kind"]=="event", "unknown_signal")
            continue
        f=min((f for f in frames if f["start"]<pos<=f["end"]),key=lambda f:f["end"]-f["start"])
        src=f["source"]
        require(src==marker["source"] and _unit(row["after"],src)["name"]==f["name"], "foreign_source")
        pg=programs[f["name"]]
        body=pg["locals"][f["body"]] if f["local"] else pg["steps"]
        op,=[s for s in body if s["i"]==s["bo"]==marker["pc"]]
        fn=marker.get("fn")
        require(op.get("fn")==fn, "different_instruction")
        if fn==LOCAL:
            sub,=[q for q in frames if q["local"] and q["source"]==src and q["body"]==fn and q["start"]==pos]
            call=private.pop(sub["end"])
            require(src==call["source"]==7001 and call["fn"]==LOCAL and call["pc"]==op["i"]
                    and pg["local_inputs"][fn]==list(call["inputs"])==["cardToCheck"]
                    and pg["local_outputs"][fn]==list(call["outputs"])==[]
                    and not op.get("outs") and pos not in lookup,"unconfirmed_local_return")
            continue
        if pos not in lookup:
            require(fn is None,"missing_dispatch")
            continue
        item=lookup.pop(pos)
        name=item["fn"]
        require(name in READ|ARRAYS|NESTED|WRITE and src==item["source"]
                and (name==fx.OFFER or item["consumed"]==0) and (name in NESTED or item["end"]==pos)
                and pos<=item["end"]<=f["end"],"unverified_dispatch_"+name)
        if fn!=name:
            require(fn is None and name in ARRAYS and op.get("src",{}).get("call")==name,"unbound_expression")
            continue
        pins=op.get("outs",[])
        results=item["result"] if len(pins)>1 else [item["result"]]
        require(not pins or len(pins)==len(results),"unconfirmed_output_count")
        for index,pin in enumerate(pins):
            out=written[src,op["i"],fn,pin["slot"],pin["param"]].popleft()
            if "value" not in out:
                require(results[index] is None,"missing_return_not_null")
                continue
            require(out["value"] is not None and digest(out["value"])==digest(out["result"])==digest(results[index]),
                    "incorrect_readback")
            if len(pins)>1:
                require(out["pos"]==pos and out["index"]==index and out["count"]==len(pins),"tuple_mismatch")
            if fn in NESTED:
                require(out["is_integer"] and not out["is_object"] and type(out["value"]) is int,
                        "object_in_integer_slot")
    require(not any(written.values()) and not lookup and not private,"unmatched_dispatch_or_slot")
    for item in row["variables"]:
        marker=row["trace"][item["pos"]-1]
        op,=[s for s in programs[_unit(row["after"],7001)["name"]]["locals"][LOCAL] if s["i"]==marker["pc"]]
        require(item["source"]==marker["source"]==7001 and item["pc"]==marker["pc"]
                and digest(item["result"])==digest(item["value"]) and op.get("dst")==item["slot"]=="tempCard"
                and op.get("dst_scope")=="instance","unverified_variable")


def _admission(row, scene):
    pack=scene["pack"]
    air=bool(scene["receiver"])
    short=pack=="short"
    fail=pack in ("miss","too_strong")
    gate=scene["self_gate"]
    queries=row["target_queries"]
    ids=([22] if short else [22,1,41,22,1,41,22]) if air else [None] if gate else []
    require([q["target"] for q in queries]==ids and row["legal"] is (not short and not (air and fail))
            and row["acted"] is (not short and not fail)
            and row["allowed"] is ((not fail and not (air and short)) if gate else None)
            and bool(row["rejected"]) is (row["allowed"] is False),"wrong_target_gate")
    expected="kredit 不足" if short else "no_legal_play_target" if air and fail else ""
    require(row["reason"]==expected and row["actions"]==0 and
            row["setup"]==(queries[3 if air and not short else 0]["pos"] if queries else 0),"unbound_admission")
    frames=[f for f in row["output_frames"] if f["body"]=="CanPlayFromHand"]
    calls=[r for r in row["receipts"] if r["fn"]=="GetTargetedCard"]
    require(len(calls)==(len(ids) if air and not fail else 0),"wrong_board_query_count")
    for i,(q,f) in enumerate(zip(queries,frames,strict=True)):
        out=q["outputs"]
        uid=q["target"]
        require(q["required"] is air and q["direct"] is (i==0) and q["source"]==f["source"]==31
                and f["local"] and f["end"]==q["pos"]
                and set(out)=={"canIt","reason","reasonParam1","reasonParam2","targetedCard"}
                and out["canIt"] is (not fail and (not air or uid==22))
                and out["targetedCard"]==(uid if not fail else None)
                and (not fail or out["reason"]==row["rejected"]),"unverified_target_declaration")
        if air and not fail:
            item=calls[i]
            require(f["start"]<item["start"]<=f["end"] and item["inputs"]==[31,None,None]
                    and item["result"]==[True,uid] and out["reasonParam1"]==("5" if uid==22 else ""),
                    "wrong_board_query")
    if not row["acted"]:
        require(not any(row[k] for k in ("history","windows","created","moved","movements","options","replies",
                                         "offers","filters","responses","awaiting","waiting","last_hand_target"))
                and digest(row["before"])==digest(row["after"]) and row["setup"]<=len(row["trace"]),
                "mutation_after_denial")


def inspect(row,scene,data):
    require(digest(row["scene"])==digest(scene) and row["limit"]==9 and not any(row[k] for k in
            ("error","stop_further_actions","faults","unimplemented_calls","unsupported_ops","variant_fallbacks",
             "truncated","reveals","pending","exiles")), "incomplete_engine")
    require(digest(scene)==digest(dict(fx.scene(scene["name"],data,scene["pack"]),
                                       owner=scene["owner"],enabled=scene["enabled"])), "unbound_scene")
    _steps(row,data)
    _admission(row,scene)
    pred=data["predicates"][scene["name"]]
    stages=pred["stages"] if scene["enabled"] and scene["picks"][0]>=0 else 1
    attempts=stages if row["acted"] else 0
    answered=sum(i>=0 for i in scene["picks"][:attempts])
    paused=attempts!=answered and pred["wait"]
    require(len(row["replies"])==len(row["options"])==attempts and len(row["responses"])==2*attempts
            and len(row["windows"])==answered and row["waiting"] is row["awaiting"] is paused,
            "incorrect_queue_lifecycle")
    plays=[f for f in row["output_frames"] if f["body"]==fx.PLAY]
    answers=[f for f in row["output_frames"] if f["body"]==fx.ANSWER]
    require(len(plays)==attempts and len(answers)==(answered if scene["enabled"] else 0),"wrong_callback_count")
    start=row["target_queries"][-1]["pos"] if scene["receiver"] and row["acted"] else row["setup"]
    for i,f in enumerate(plays):
        reply=row["replies"][i]
        require(f["source"]==31 and not f["local"] and f["start"]==start and f["end"]==reply["position"]
                and row["trace"][start]["pc"]==pred["play"], "wrong_play_callback")
        start=f["end"]
        if i>=answered:
            continue
        w=row["windows"][i]
        require(w["start"]==start+1 and row["trace"][start]["name"]==fx.ANSWER,"unbound_reply_event")
        if scene["enabled"]:
            frame=answers[i]
            require(not frame["local"] and frame["source"]==31 and frame["subject"]==row["trace"][start]["target"]
                    and w["start"]==frame["start"] and w["end"]==frame["end"]
                    and row["trace"][w["start"]]["pc"]==pred["entry"],"wrong_reply_callback")
        else:
            require(w["start"]==w["end"] and digest(w["before"])==digest(w["after"]),"withheld_callback_ran")
        start=w["end"]
    require(not attempts or start==len(row["trace"]),"unknown_followup")
    return row["windows"]


def repair(row,trials,data,helpers):
    """Run the shared selector/JSON checks, auditing child-only unread outputs separately."""
    for trial in trials:
        require([e for e in trial["evidence"] if e["fn"]==fx.BOARD]==row["evidence"],"different_spawn_in_trial")
    missing=[m for m in row["missing"] if m["source"]!=31]
    require(row["diagnostics"]==[f"[!] {x['fn']} 返回 null，输出槽未写入" for x in row["missing"]],
            "unknown_warning")
    child=[]
    if missing:
        m,=missing
        key=_unit(row["after"],m["source"])["name"]
        require(m["source"]==7001 and m["fn"]=="ChangeKreditCost" and len(trials)==3
                and row["missing"][-1]==m and _static(m,data["programs"][key],data["proofs"][key],helpers)=="bool",
                "unverified_child_return")
        child=[dict(m,basis="unread_dual")]
    cleaned=[]
    for i,t in enumerate(trials):
        others=[e for e in t["evidence"] if e["fn"]!=fx.BOARD]
        results=t["outputs"]
        if child:
            event=others[-1]
            result,=[o for o in results if _slot_signature(o)==_slot_signature(m)]
            require(event["source"]==7001 and event["fn"]==m["fn"] and event["original_null"]
                    and event["forced"] is result["result"] is result["value"] is (i==1),"unconfirmed_unread_dual")
            others=others[:-1]
            results=[o for o in results if o is not result]
        cleaned.append(dict(t,evidence=others,outputs=results))
    baseline=dict(row,evidence=[],missing=row["missing"][:len(row["missing"])-len(missing)],
                  diagnostics=row["diagnostics"][:len(row["diagnostics"])-len(missing)])
    return shared_repair(baseline,cleaned,data,helpers)+child
