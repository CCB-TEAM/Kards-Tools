"""Only effects on the selected physical instance count. Admission, bookkeeping and payment do not."""
from collections import defaultdict

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.evidence import _difference,_normalize,_receipt
from ..veteran_contexts.verification import _unit
from . import fixtures as fx,receipts,settlement


def _stamp(sample):
    return digest({k:sample[k] for k in ("scene","experiment","target","settlement","difference","mirror_basis",
                                        "complete","checked","transition_observed","negative_verified")})


def _unit_view(state,uid):
    return {k:_unit(state,uid)[k] for k in ("id","name","defense","max_defense","attack","zone","owner","slot")}


def _negative(scene):
    pack,family=scene["pack"],scene["stimulus"]
    denied=pack in ("short","miss","above","missing","wounded") or (pack=="foreign" and family=="hq_margin")
    negative=denied or pack in ("zero","trailing","support") or (
        pack=="foreign" and family in ("front_cost","prior_infantry"))
    return denied,negative


def assess(scene,active,withheld,trials,data,helpers,seed):
    first,control=active[0],withheld[0]
    exp=dict(active=_receipt(first),control=_receipt(control),repeats=[digest(active[1]),digest(withheld[1])],
             trials=[digest(t) for t in trials])
    sample=dict(scene=scene,checked=False,accepted=False,complete=False,negative_verified=False,difference={},
                transition_observed=False,grade="red",issues=[],ok=False,output_verified=False,
                effect_verified=False,eligible=False,experiment=exp)
    try:
        name=scene["name"]
        pred=data["predicates"][name]
        uid=scene["receiver"]
        require(len(active)==len(withheld)==2 and exp["repeats"]==[digest(first),digest(control)] and
                (not trials or len(trials)==3 and exp["trials"][0]==exp["trials"][2]),"unstable_targeted_play")
        w,a=receipts.inspect(first,scene,data)
        b,c=receipts.inspect(control,dict(scene,enabled=False),data)
        require(all(digest(first[k])==digest(control[k]) for k in
                    ("initial","prepared","preparation","before","prior_acted","prior_legal","target_queries",
                     "setup","actions","allowed","rejected","legal","acted","reason","created","draw_checks"))
                and bool(w)==bool(b),"different_target_setup")
        exp["returns"]=receipts.repair(first,[t[0] for t in trials],data,helpers)
        exp["control_returns"]=receipts.repair(control,[t[1] for t in trials],data,helpers)
        ordinary=settlement.Check(control,data,seed).verify(b,c)
        actual=settlement.Check(first,data,seed).verify(w,a)
        require(ordinary["cost"]==actual["cost"] and not ordinary["writes"] and not ordinary["applied"]
                and not ordinary["local_results"] and not ordinary["destroyed"] and not exp["control_returns"],
                "different_withheld_play")
        if w:
            require(w["start"]==b["start"] and digest(w["before"])==digest(b["before"])
                    and first["trace"][:w["start"]]==control["trace"][:b["start"]]
                    and digest(control["after"])==digest(w["before"]),"different_launch")
            sample["difference"]=dict(in_window=_difference(w["before"],w["after"]),
                                      final_vs_control=_difference(control["after"],first["after"]))
        else:
            require(digest(control["after"])==digest(first["after"]),"denied_play_changed")
        status=[first[k] for k in ("initial","prepared","preparation","before","after") if first[k] is not None]
        status.append(control["after"])
        actual.update(writes=[list(u) for u in actual["writes"]],before=_unit_view(control["after"],uid),after=_unit_view(first["after"],uid),
                      withheld_sha256=ordinary["final_sha256"],credits_before=first["before"]["credits"],
                      credits_after=first["after"]["credits"],held_cost=ordinary["cost"])
        denied,negative=_negative(scene)
        changed=actual["before"]!=actual["after"]
        require(changed is not negative and bool(w) is not denied and
                changed==bool(actual["value"] or actual["destroyed"]),"unconfirmed_result")
        q=first["target_queries"][0]
        sample.update(complete=True,checked=changed,negative_verified=negative,transition_observed=changed,
                      mirror_basis=digest([_normalize(dict(s,restrictions=[]),scene) for s in status]),
                      settlement=actual,target=dict(source=31,event=fx.PLAY,entry=pred["entry"],pc=pred["pc"],
                        gate_pc=pred["gate_pc"],slots=pred["gate_slots"],direct=q["direct"],receiver=q["target"],
                        output=q["outputs"],available=first["legal"],allowed=first["allowed"],acted=first["acted"],
                        rejected=first["rejected"],reason=first["reason"],scans=len(first["target_queries"])-1,
                        effect=pred["effect"],start=w["start"] if w else None,end=w["end"] if w else None))
        sample["record_sha256"]=_stamp(sample)
    except fx.ERRORS as exc:
        sample["issues"].append(str(exc) or "unbound_target_play")
    return sample


def _verify(sample,pred,cost):
    s,e=sample["scene"],sample["experiment"]
    t,r=sample["target"],sample["settlement"]
    denied,negative=_negative(s)
    uid=s["receiver"]
    before,after=r["before"],r["after"]
    require(sample["complete"] and not sample["issues"] and _stamp(sample)==sample["record_sha256"]
            and sample["negative_verified"] is negative and sample["checked"] is not negative
            and sample["transition_observed"] is not negative and (before!=after) is not negative
            and s["stimulus"]==pred["family"] and t["effect"]==pred["effect"]==r["effect"]
            and t["entry"]==pred["entry"] and t["pc"]==pred["pc"] and t["gate_pc"]==pred["gate_pc"]
            and t["slots"]==pred["gate_slots"] and t["source"]==31 and t["event"]==fx.PLAY
            and t["direct"] and t["receiver"]==r["target"]==before["id"]==after["id"]==uid
            and t["acted"] is t["allowed"] is (not denied) and t["output"]["canIt"] is (not denied or s["pack"]=="short")
            and t["output"]["targetedCard"]==(None if s["pack"]=="missing" else uid)
            and bool(t["rejected"])==denied and bool(t["reason"])!=t["available"],"untrusted_target_record")
    require(e["repeats"]==[e["active"]["sha256"],e["control"]["sha256"]]
            and e["active"]["before_sha256"]==e["control"]["before_sha256"]
            and e["active"]["after_sha256"]==r["final_sha256"]
            and e["control"]["after_sha256"]==r["withheld_sha256"]
            and (len(e["trials"])==3 and e["trials"][0]==e["trials"][2] if e["returns"] else not e["trials"])
            and [v["fn"] for v in e["active"]["missing"]]==[v["fn"] for v in e["returns"]]
            and not e["control_returns"],"unconfirmed_target_replay")
    require(set(r["dependencies"])=={item["name"] for item in s["entities"]} and r["move"]==s["move"]
            and r["prior"]==s["prior"] and r["credits_before"]==cost-int(s["pack"]=="short")
            and r["spent"]==s["slots"]-r["credits_before"]
            and r["credits_before"]-r["credits_after"]==r["cost"]==r["held_cost"]==(0 if denied else cost),
            "incorrect_confirmed_cost")
    if denied:
        require(t["start"] is t["end"] is None and not sample["difference"] and
                r["withheld_sha256"]==r["final_sha256"] and not r["writes"], "post_denial_effect")
        return
    diff=sample["difference"]
    require(t["available"] and t["end"]>t["start"] and diff["in_window"]==diff["final_vs_control"]
            and all(args[0]==uid for _,args in r["writes"]),"different_target_action")
    changes=diff["in_window"].get("units",{}).get(str(uid),{})
    require(changes=={k:[v,after[k]] for k,v in before.items() if v!=after[k]},"wrong_target_delta")
    if negative:
        require(not changes and not r["value"] and not r["destroyed"] and not r["applied"],"negative_applied")
        return
    require(r["writes"] and r["final_sha256"]!=r["withheld_sha256"] and bool(r["destroyed"])==(after["zone"]==8),
            "missing_target_transition")
    value=r["value"]
    if pred["effect"]==fx.HIT:
        hit,=r["applied"]
        require(value==hit["amount"]==hit["value"]==before["defense"]-after["defense"]>0
                and hit["target"]==uid and hit["source"]==31 and hit["destroyed"] is r["destroyed"]
                and (after["defense"]<=0)==r["destroyed"] and r["local_results"][-1][-1]==dict(damage=value)
                and r["writes"]==[[fx.HIT,[uid,value,31,False,False,False,None]]],"wrong_damage_consumption")
    elif pred["effect"]==fx.DESTROY:
        require(r["destroyed"] and before["defense"]==after["defense"] and
                r["writes"]==[[fx.DESTROY,[uid,31]]],"wrong_destroy_target")
    else:
        require(value>0 and changes.keys()=={"attack","defense","max_defense"} and
                all(b-a==value for a,b in changes.values()) and
                r["writes"]==[[fn,[uid,31,value,1,False,None]] for fn in fx.CHANGE],"wrong_buff_consumption")


def pair(group):
    samples=group["samples"]
    by_pack=defaultdict(list)
    group.update(accepted=False,accepted_count=0,issues=[],verified_packs=[],
                 observed=sum(r["transition_observed"] for r in samples),checked_count=sum(r["checked"] for r in samples))
    for sample in samples:
        sample.update(accepted=False,grade="red")
        sample.pop("mirror_sha256",None)
        by_pack[sample["scene"]["pack"]].append(sample)
    if not samples:
        return
    try:
        pred=group["predicate"]
        require(group["status"]=="sampled" and sorted(by_pack)==sorted(fx.packs(pred)),"missing_target_boundary")
        for pack,rows in by_pack.items():
            a,b=rows
            require({r["scene"]["owner"] for r in rows}=={1,2} and
                    all(r["scene"]["name"]==group["name"] for r in rows)
                    and dict(a["scene"],owner=1)==dict(b["scene"],owner=1),"missing_mirror")
            for row in rows:
                _verify(row,pred,group["current_cost"])
            require(a["mirror_basis"]==b["mirror_basis"] and digest(a["target"])==digest(b["target"])
                    and all(digest(a["settlement"][k])==digest(b["settlement"][k]) for k in
                            ("target","cost","spent","value","writes","contributors","dependencies","destroyed")),
                    "different_mirror_settlement")
            group["verified_packs"].append(pack)
        for row in samples:
            if row["checked"]:
                row.update(accepted=True,grade="yellow",mirror_sha256=row["mirror_basis"])
        group.update(accepted=True,accepted_count=sum(r["accepted"] for r in samples))
    except fx.ERRORS as exc:
        group["issues"].append(str(exc) or "incomplete_target_group")


def validate(sample,row):
    t,r=sample["target"],sample["settlement"]
    require(sample["accepted"] and sample["record_sha256"]==_stamp(sample) and t["event"]==fx.PLAY
            and t["entry"]==row["entries"][fx.PLAY] and t["source"]==31 and sample["scene"]["name"]==row["id"]
            and t["acted"] and t["available"] and t["allowed"] and t["receiver"]==t["output"]["targetedCard"]
            and fx.GET in row["dependencies"] and t["effect"] in row["dependencies"] and r["cost"]==row["cost"]
            and r["target"]==t["receiver"] and r["final_sha256"]!=r["withheld_sha256"] and r["writes"],
            "出牌门禁、目标实体或结算不符")
