"""Check every pool read, random draw, assigned integer and final location in the measured callback."""
from collections import Counter,defaultdict
from copy import deepcopy

from ..bytecode import require
from ..pool_spawns.evidence import equal,phase,_assert_empty,_index,_piece,ZONES
from ..storage import digest
from . import tables
from .predict import BATTLE,EVENT,DEATH,END,PREDICATE,TAG
from .fixtures import ERRORS


def _clean(q):
    require(not any(q[k] for k in ("error","waiting","last_pick","unsupported","unresolved","faults","gaps",
            "stop_further_actions")),"kernel_or_dependency_gap")


def _before(row,t,data):
    state=row["before"]
    owner=t["owner"]
    paid=t["event"]==EVENT
    roster=data["db"]["definitions"]
    require(row["count"]==len(roster),"incomplete_roster")
    first=_index(state)
    require(first.keys()==({1,41,31,12} if t["target"] else {1,41,31}),"unexpected_initial_entity")
    for side,key in ((1,1),(2,41)):
        require(first[key]["owner"]==side and first[key]["zone"]==ZONES[side+4]
                and first[key]["defense"]==20 and first[key]["slot"]==0,"invalid_headquarters")
    _piece(first[31],roster[t["id"]],t["id"],owner,owner+(2 if paid else 4),int(not paid))
    if t["target"]:
        side=3-owner if t["enemy"] else owner
        obj=first[12]
        if t["event"]==END:
            require(obj["zone"]==("DeckLeft" if side==1 else "DeckRight"),"invalid_natural_draw_target")
            _piece(dict(obj,zone=ZONES[side+2]),roster[t["target"]],t["target"],side,side+2,0)
        else:
            _piece(obj,roster[t["target"]],t["target"],side,7 if t["front"] else side+4,int(not t["front"]))
    credits=(roster[t["id"]]["cost"]-int(t["short"])) if paid else 0
    slots=[12,12]
    slots[owner-1]=t["cap"]
    equal(state,dict(cards=state["cards"],seed=t["seed"]&0xffffffff,cursor=0,effects=0,restrictions=0,
                     left=credits if owner==1 else 0,right=credits if owner==2 else 0,slots=slots),"initial_state")


def _admit(q,t,gate,log,data,enabled):
    _clean(q)
    equal(q["trial"],dict(t,mode="spawn",enabled=enabled),"different_fixture")
    require(q["used_triggers"]==data["tags"][t["id"]],"unexpected_registration")
    _before(q,t,data)
    can=log is not None
    paid=t["event"]==EVENT
    if gate:
        phase(q["predicate"],gate)
        require(q["allowed"] is can,"predicate_mismatch")
    else:
        require(q["predicate"] is q["allowed"] is None,"unexpected_target")
    require(q["events"]==int(can) and q["legal"] is (can if paid else None) and q["played"] is (can and paid),
            "admission_mismatch")
    names=[f"<local-ran:{n}>" for model in (gate,log if enabled else None) if model
           for n,_ in model["frames"] if n not in (PREDICATE,EVENT,END,DEATH)]
    equal(q["diagnostics"],dict(Counter(names)),"unknown_diagnostic")
    if not can or not enabled:
        _assert_empty(q["action"])
        require(not any(q[k] for k in ("observed","requested","checks","creations","tag_writes","table_rows")),
                "unexpected_creation")
    if not can:
        require(q["reason"]==("kredit 不足" if t["short"] else "no_legal_play_target")
                and not q["signals"] and not q["opening"] and not q["closing"] and not q["moves"]
                and not q["history"] and q["before"]==q["after"],"mutation_after_denial")
        return
    if t["event"]==EVENT:
        args,target=[],12 if t["target"] else None
    elif t["event"]==END:
        args,target=[1],None
    else:
        args,target=[12,False],31
    equal(q["signals"],[dict(name=t["event"],source=31,target=target,args=args)],"additional_event")
    opening=deepcopy(q["before"])
    if paid:
        opening.update(left=0,right=0)
    if t["event"]!=END:
        _index(opening)[31]["zone"]="Discard"
    equal(q["opening"],opening,"wrong_window_start")


def _settle(q,t,log,data):
    owner=t["owner"]
    event=t["event"]
    expected=deepcopy(q["opening"])
    final=_index(expected)
    moves=[]
    parts=[]
    if event!=END:
        moves.append({"id":31,"from":_index(q["before"])[31]["zone"],"to":"Discard"})
    destroy=["ZActionLeaveBoardOrOwner","ZActionPersistCustomFields","ZActionDestroyUnit","ZActionPersistCustomFields"]
    if event==DEATH:
        parts.extend(destroy)
    if event==EVENT:
        parts.append("ZActionPlayOrderCardFromHand")
    made=[]
    if log:
        phase(q["action"],log,entry="event" if event==EVENT else "flow")
        equal(q["table_rows"],[dict(source=31,slot=x["slot"],row={tables.FIELD:x["vectors"]},readback=True)
                               for x in log["rows"]],"different_table")
        if log["rows"]:
            require(log["rows"][-1]["key"]==str(t["cap"]) and sum(log["combo"])==t["cap"],"wrong_budget")
        keys=[d["selected"] for d in log["draws"]]
        equal(q["requested"],keys,"wrong_template")
        require(len(keys)==len(q["creations"])==len(q["checks"])==len(q["observed"]),"unconfirmed_count")
        writes=list(q["action"]["spawns"])
        expected.update(seed=log["end"],cursor=len(log["ranges"]))
        for op,call in zip(log["actions"],q["action"]["returns"],strict=True):
            if op["fn"]=="DestroyCard":
                require(call["fn"]=="DestroyCard" and call["target"]==12 and call["pc"]==op["pc"]
                        and call["count"]==2 and call["source"]==31 and call["returned"] is None,"wrong_removed_card")
                moves.append({"id":12,"from":final[12]["zone"],"to":"Discard"})
                final[12]["zone"]="Discard"
                parts.extend(destroy)
                continue
            i=len(made)
            key=op["key"]
            uid=1001+i
            dest=op["location"]
            slot=sum(v["zone"]==ZONES[dest] for v in final.values())
            require(op["fn"]==BATTLE and dest==(7 if t["front"] else owner+4) and slot<5 and not op["blitz"]
                    and key==keys[i] and op["declared"],"invalid_board_position")
            parts.append("ZActionSpawnCard")
            equal(call,dict(fn=BATTLE,source=31,pc=op["pc"],count=12,side=owner,target=None,front=t["front"],
                            key=key,instigator=31,returned=uid,kind="Int32"),"wrong_creation_return")
            equal(writes.pop(0),dict(source=31,fn=BATTLE,index=op["pc"],slot=op["slot"],kind="Int32",actual=uid),
                  "wrong_numeric_write")
            equal(q["observed"][i],dict(fn=BATTLE,flag=True,spawner=31,spawned=uid,method=6,trace=None),
                  "unresolved_entry")
            created=q["creations"][i]
            check=q["checks"][i]
            stats=data["db"]["definitions"][key]
            require(created["id"]==check["unit"]["id"]==uid and check["same"] and check["entered_play_on_turn"]==1
                    and check["index"]==op["pc"] and check["source"]==31
                    and check["used_triggers"]==data["tags"].get(key,[]),"unbound_child")
            _piece(created,stats,key,owner,dest,0)
            _piece(check["unit"],stats,key,owner,dest,slot)
            final[uid]=dict(check["unit"])
            made.append(dict(key=key,id=uid,slot=slot,zone=dest,pc=op["pc"],method=6,output=10))
        tags=[]
        for tag in log["tags"]:
            label,uid=tag["label"],tag["id"]
            tags.append(dict(source=31,index=tag["index"],args=[label,uid,31,False,False,False,None],
                             result=False,grants={label:[31]}))
            equal(writes.pop(0),dict(source=31,fn=TAG,index=tag["index"],slot=tag["slot"],kind="Boolean",actual=False),
                  "unbound_tag_pin")
            final[uid]["custom_ability"]=label
            parts.append("ZActionCustomAbilityAdd")
        equal(q["tag_writes"],tags,"wrong_grant_source")
        require(not writes,"unexpected_output")
    expected["cards"]=sorted(final.values(),key=lambda c:c["id"])
    equal(q["moves"],moves,"different_movement")
    equal(q["closing"],expected,"wrong_callback_result")
    if event==END:
        side=owner if t["opposite"] else 3-owner
        final[12]["zone"]=ZONES[side+2]
        expected["left" if side==1 else "right"]=12
        parts.append("ZActionDrawCardFromDeck")
    else:
        side=3-owner if t["opposite"] else owner
    require(q["turn"]==1+int(event==END) and q["active"]==side and q["frontline_owner"]==(owner if t["front"] else 0),
            "turn_or_frontline_mismatch")
    equal([p for a in q["history"] for p in a["parts"]],parts,"wrong_engine_actions")
    equal(q["after"],expected,"additional_state_change")
    return made


def _compare(t,plan,pair,data):
    gate,log=plan
    on,off=pair
    for q,enabled in zip(pair,(True,False),strict=True):
        _admit(q,t,gate,log,data,enabled)
    for key in ("before","opening","predicate","legal","allowed"):
        equal(on[key],off[key],"unmatched_control")
    if not log:
        return []
    _settle(off,t,None,data)
    made=_settle(on,t,log,data)
    require(bool(made)==(on["after"]!=off["after"]),"unattributed_change")
    return made


def _controls(active,registration,source,challenge,data,log):
    n=active["trial"]["id"]
    require(registration["used_triggers"]==data["tags"][n]+data["dormant"][n],"unconfirmed_dormant_label")
    equal(active,dict(registration,used_triggers=active["used_triggers"]),"label_sensitive")
    if challenge:
        patched=deepcopy(active)
        patched["trial"]["mode"]="contrast"
        for t in patched["tag_writes"]:
            t["result"]=True
        for p in patched["action"]["spawns"]:
            if p["fn"]==TAG:
                p["actual"]=True
        equal(challenge,patched,"tag_pin_consumed")
    if data["predicates"][n]["site"]["added"]:
        projected=deepcopy(active)
        projected["action"]["spawns"]=[o for o in projected["action"]["spawns"] if o["fn"]!=BATTLE]
        if projected["tag_writes"]:
            require(challenge and projected["action"]["spawns"][0]["fn"]==TAG,"missing_grant_contrast")
            projected["tag_writes"]=[]
            projected["action"].update(spawns=[],pcs=log["pcs"]-2,trace=log["without_pin_trace"])
            projected["history"]=[a for a in projected["history"] if a["parts"]!=["ZActionCustomAbilityAdd"]]
            for k in ("after","closing"):
                _index(projected[k])[1001]["custom_ability"]=None
        equal(source,projected,"unexpected_original_pin_delta")
    else:
        equal(source,active,"declared_pin_changed")


def _stamp(s):
    return digest({k:s[k] for k in ("scene","experiment","settlement","target","pool_test","checked",
                                     "negative_verified","transition_observed","mirror_basis")})


def assess(case,pairs,registration,source,tag,data):
    t,primary,sensitivity,client=case
    n=t["id"]
    pred=data["predicates"][n]
    a,b,c,d=pairs
    experiment=dict(active=digest(a[0]),control=digest(a[1]),repeats=[digest(q) for q in b],
                    client=[digest(q) for q in c],client_repeats=[digest(q) for q in d],
                    registration=digest(registration),original=digest(source),contrast=digest(tag) if tag else None,
                    errors=[dict(faults=q["faults"],error=q["error"],diagnostics=q["diagnostics"],
                                 extra=q["action"]["extra"],gaps=q["gaps"]) for q in (a[0],c[0])])
    s=dict(scene=dict(t,name=n),target=dict(source=31,event=t["event"],entry=pred["entry"],effect=BATTLE),
           experiment=experiment,pool_test=sensitivity,settlement={},grade="red",eligible=False,
           effect_verified=False,output_verified=False,accepted=False,checked=False,transition_observed=False,
           negative_verified=False,issues=[])
    try:
        require([experiment["active"],experiment["control"]]==experiment["repeats"]
                and experiment["client"]==experiment["client_repeats"],"unstable_random_replay")
        required={n,*([t["target"]] if t["target"] else []),*(r["selected"] for path in (primary,client)
                  for r in (path[1] or {}).get("draws",[]))}
        errors=sorted({issue for k in required for issue in data["issues"][k]})
        require(not errors,",".join(errors))
        made=_compare(t,primary,a,data)
        other=_compare(t,client,c,data)
        _controls(a[0],registration,source,tag,data,primary[1])
        log=primary[1] or {}
        record=dict(generated=made,client=other,dependencies=sorted(required),combo=log.get("combo",[]),
                    tags=log.get("tags",[]),cost=(data["db"]["definitions"][n]["cost"] if
                    a[0]["played"] else 0),trace=log.get("trace"),queries=log.get("reads",[]),
                    draws=log.get("draws",[]),client_draws=(client[1] or {}).get("draws",[]),
                    end=log.get("end"),opening=digest(a[0]["opening"]),closing=digest(a[0]["closing"]),
                    after_sha256=digest(a[0]["after"]),withheld_sha256=digest(a[1]["after"]))
        s.update(settlement=record,transition_observed=bool(made))
        require(not sensitivity["gate_changed"] and not sensitivity["result_changed"] and made==other,
                "reservation_sensitive")
        s.update(checked=bool(made),negative_verified=not made,mirror_basis=digest([
                 dict(t,owner=1),[dict(x,zone=7 if x["zone"]==7 else 5) for x in made],
                 record["trace"],record["draws"],record["client_draws"],record["tags"],record["combo"]]))
        s["record_sha256"]=_stamp(s)
    except ERRORS as exc:
        s["issues"].append(str(exc) or "incomplete_evidence")
    return s


def _verify(s):
    r=s["settlement"]
    exp=s["experiment"]
    require(not s["issues"] and s["record_sha256"]==_stamp(s)
            and s["checked"] is s["transition_observed"] is bool(r["generated"])
            and s["negative_verified"] is not s["checked"] and r["generated"]==r["client"]
            and exp["repeats"]==[exp["active"],exp["control"]] and exp["client"]==exp["client_repeats"]
            and not s["pool_test"]["result_changed"] and not s["pool_test"]["gate_changed"],
            "incomplete_or_changed_catalog_sample")
    if s["checked"]:
        require(r["opening"]!=r["closing"] and r["after_sha256"]!=r["withheld_sha256"],"no_observed_effect")
        for i,(v,p,q) in enumerate(zip(r["generated"],r["draws"],r["client_draws"],strict=True)):
            require(v["id"]==1001+i and v["key"]==p["selected"]==q["selected"]
                    and v["slot"]<5 and v["method"]==6 and v["output"]==10
                    and p["actual"][p["index"]]==v["key"]==q["actual"][q["index"]],"wrong_pool_selection")


def pair(group):
    grouped=defaultdict(list)
    rows=group["samples"]
    group.update(accepted=False,accepted_count=0,issues=[],checked_count=sum(s["checked"] for s in rows))
    for s in rows:
        s.update(grade="red",accepted=False)
        s.pop("mirror_sha256",None)
        grouped[digest(dict(s["scene"],owner=1))].append(s)
    if not rows or group["status"]!="sampled":
        return
    try:
        ready=[]
        boundary=False
        for pair_rows in grouped.values():
            a,b=pair_rows
            require({a["scene"]["owner"],b["scene"]["owner"]}=={1,2},"missing_owner_swap")
            if a["issues"] or b["issues"]:
                continue
            for s in (a,b):
                _verify(s)
            require(a["mirror_basis"]==b["mirror_basis"],"asymmetric_result")
            if a["negative_verified"]:
                boundary=True
            elif a["checked"]:
                ready.extend(pair_rows)
        require(boundary,"no_negative_control")
        for s in ready:
            s.update(grade="yellow",accepted=True,mirror_sha256=s["mirror_basis"])
        group.update(accepted=bool(ready),accepted_count=len(ready))
    except ERRORS as exc:
        group["issues"].append(str(exc) or "missing_comparison")


def validate(s,row):
    _verify(s)
    target=s["target"]
    require(s["accepted"] and s["checked"] and s["scene"]["name"]==row["id"] and target["source"]==31
            and target["event"]==s["scene"]["event"] and target["entry"]==row["entries"][target["event"]]
            and target["effect"] in row["dependencies"] and
            s["settlement"]["cost"]==(row["cost"] if target["event"]==EVENT else 0),"catalog_entry_changed")
