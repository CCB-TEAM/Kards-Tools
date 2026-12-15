"""Keep the original empty slots, active/withheld pair, side swaps and negative packs distinct."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.evidence import _difference,_normalize,_receipt
from ..veteran_contexts.verification import _unit
from . import fixtures as fx,receipts,settlement


def _stamp(sample):
    return digest({k:sample[k] for k in ("scene","experiment","target","settlement","difference","mirror_basis",
                                        "complete","checked","transition_observed","negative_verified")})


def _original(row,prior,sites,pred,result):
    """Only the restored output writes, and effects directly reading their IDs, may differ."""
    add={s["pc"] for s in sites if s["added"]}
    projected=deepcopy(row)
    added=[o for o in projected["outputs"] if o["source"]==31 and o["fn"]==fx.SPAWN and o["pc"] in add]
    projected["outputs"]=[o for o in projected["outputs"] if o not in added]
    if result["grants"] and added:
        require([o["value"] for o in added]==[7001,7002] and pred["grants"]==["GiveGuard","GiveShock"],
                "unbound_recipient_difference")
        for value,fn in enumerate(pred["grants"],7001):
            call,=[c for c in projected["receipts"] if c["fn"]==fn]
            require(call["inputs"][0]==value,"wrong_grant_id")
            call["inputs"][0]=None
            for state in (projected["windows"][-1]["after"],projected["after"]):
                unit=_unit(state,value)
                unit["words"].remove(fn[4:])
                if fn=="GiveGuard":
                    require(unit["abilities"].pop("guard")==[31],"unbound_guard_source")
        projected["history"]=[h for h in projected["history"] if h["parts"] not in
                              [["ZAction"+f] for f in pred["grants"]]]
    require(digest(projected)==digest(prior),"other_change_after_rebinding")
    return dict(sha256=digest(prior),changed=[o["pc"] for o in added],
                missing=prior["missing"],warnings=prior["diagnostics"],
                grant_targets=[c["inputs"][0] for c in prior["receipts"] if c["fn"] in ("GiveGuard","GiveShock")])


def _verify_arm(scene,arm,data,helpers,seed):
    rows,trials,registration,original=arm
    row=rows[0]
    require(len(rows)==2 and digest(row)==digest(rows[1])==digest(registration),"unstable_or_registration_sensitive")
    receipts.inspect(row,scene,data)
    proof=receipts.repair(row,trials,data,helpers)
    result=settlement.Check(row,data,seed).settle()
    sites=data["sites"][scene["name"]]
    base=_original(row,original,sites,data["predicates"][scene["name"]],result)
    record=dict(_receipt(row),repeat=digest(rows[1]),registration=digest(registration),original=base,
                trials=[digest(t) for t in trials],returns=proof,
                events=[m for m in row["trace"] if m["kind"]=="event"],
                windows=[dict(start=w["start"],end=w["end"],before=digest(w["before"]),
                              after=digest(w["after"])) for w in row["windows"]],
                outputs=[o for o in row["outputs"] if o["fn"]==fx.SPAWN],
                changes=[[c["source"],c["fn"],c["inputs"],c["result"]]
                         for c in row["receipts"] if c["fn"] in receipts.WRITE])
    return row,result,record


def assess(scene,arms,data,helpers,seed):
    exp=dict(active=_receipt(arms[0][0][0]),control=_receipt(arms[1][0][0]))
    sample=dict(scene=scene,checked=False,accepted=False,complete=False,negative_verified=False,difference={},
                transition_observed=False,grade="red",issues=[],ok=False,output_verified=False,
                effect_verified=False,eligible=False,experiment=exp)
    try:
        name=scene["name"]
        pred=data["predicates"][name]
        main,actual,exp["active"]=_verify_arm(scene,arms[0],data,helpers,seed)
        control,held,exp["control"]=_verify_arm(dict(scene,enabled=False),arms[1],data,helpers,seed)
        exp["repeats"]=[exp[k]["repeat"] for k in ("active","control")]
        require(all(digest(main[k])==digest(control[k]) for k in
                ("initial","before","templates","actions","moved","acted","reason","legal","checkpoints","target_queries"))
                and len(main["windows"])==len(control["windows"]) and not held["spawned"]
                and actual["cost"]==held["cost"],"different_preconditions")
        if main["windows"]:
            for a,b in zip(main["windows"],control["windows"],strict=True):
                require(digest(a["before"])==digest(b["before"]) and b["before"]==b["after"],
                        "changed_window_input")
            a,b=main["windows"][0],control["windows"][0]
            require(a["start"]==b["start"] and main["trace"][:a["start"]]==control["trace"][:b["start"]],
                    "different_callback_start")
            w=main["windows"][-1]
            sample["difference"]=dict(in_window=_difference(w["before"],w["after"]),
                                      final_vs_control=_difference(control["after"],main["after"]))
            require(digest(sample["difference"]["in_window"])==digest(sample["difference"]["final_vs_control"]),
                    "window_disagrees_with_final")
        changed=settlement.expected_effect(pred,scene["pack"])
        require(changed==bool(actual["spawned"]) and changed==(digest(main["after"])!=digest(control["after"])),
                "unattributed_spawn")
        states=[main["initial"],main["before"],main["after"],control["after"],*main["checkpoints"]]
        states.extend(s for row in (main,control) for w in row["windows"] for s in (w["before"],w["after"]))
        sample.update(complete=True,checked=changed,negative_verified=not changed,transition_observed=changed,
                      mirror_basis=digest([_normalize(dict(s,restrictions=[]),scene) for s in states]),
                      settlement=dict(actual,held_cost=held["cost"],withheld_sha256=digest(control["after"])),
                      target=dict(source=31,event=scene["event"],entry=pred["entry"],subject=scene["receiver"],
                                  allowed=main["legal"],effect=fx.SPAWN,paid=pred["paid"],family=pred["family"],
                                  output_slot=10,current_pin_sites=data["sites"][name]))
        sample["record_sha256"]=_stamp(sample)
    except fx.ERRORS as exc:
        sample["issues"].append(str(exc) or "incomplete_spawn_trial")
    return sample


def _verify(s,pred):
    require(s["complete"] and not s["issues"] and s["record_sha256"]==_stamp(s),"incomplete_or_changed_sample")
    exp,t,result=s["experiment"],s["target"],s["settlement"]
    positive=settlement.expected_effect(pred,s["scene"]["pack"])
    require(s["checked"] is s["transition_observed"] is positive and s["negative_verified"] is not positive
            and t["family"]==pred["family"] and t["entry"]==pred["entry"] and t["event"]==pred["event"]
            and t["paid"] is pred["paid"] and t["source"]==31 and t["output_slot"]==10
            and result["cost"]==result["held_cost"] and t["allowed"] is (s["scene"]["pack"] not in ("short","invalid"))
            and bool(result["cost"]) is (t["paid"] and t["allowed"]),"unknown_boundary")
    for i,k in enumerate(("active","control")):
        arm=exp[k]
        require(arm["sha256"]==arm["repeat"]==arm["registration"]==exp["repeats"][i]
                and not (arm["issues"] or arm["error"] or arm["waiting"] or arm["stop"] or arm["calls"])
                and all(m["fn"] in {r["fn"] for r in arm["returns"]} for m in arm["missing"])
                and (not arm["trials"] or len(arm["trials"])==3 and arm["trials"][0]==arm["trials"][2]),
                "unknown_repetition_or_return")
    require(not exp["control"]["outputs"] and exp["control"]["after_sha256"]==result["withheld_sha256"]
            and bool(result["spawned"])==positive and
            (exp["active"]["after_sha256"]!=exp["control"]["after_sha256"])==positive,"control_spawned")
    if not positive:
        return
    delta=s["difference"]
    require(delta["in_window"] and digest(delta["in_window"])==digest(delta["final_vs_control"]),
            "no_attributable_effect")
    spawned=result["spawned"]
    flags=pred["flags"][:2] if pred["event"]==fx.END else pred["flags"]
    for child,flag,pin in zip(spawned,flags,exp["active"]["outputs"],strict=True):
        old,new=delta["in_window"]["units"][str(child["id"])]["existence"]
        require(old is None and new["id"]==child["id"]==pin["value"]==pin["result"]
                and child["name"]==new["name"] and child["slot"]==new["slot"] and 0<child["slot"]<5
                and new["zone"]==new["owner"]+4 and child["method"]==(6 if flag else 3)
                and pin["fn"]==fx.SPAWN and pin["source"]==31 and pin["param"]==10 and pin["is_integer"]
                and pin["pc"]==child["pc"] and child["pc"] in pred["pcs"],"changed_creation_identity")
    if result["grants"]:
        require(result["grants"]==["GiveGuard","GiveShock"] and len(spawned)==2,"invalid_grant_targets")
        for fn,child in zip(result["grants"],spawned,strict=True):
            require(fn[4:] in delta["in_window"]["units"][str(child["id"])]["existence"][1]["words"],
                    "missing_keyword_grant")
    if t["event"] in fx.DELAY:
        require(len(exp["active"]["windows"])==2 and result["drawn"]==[45,46] and result["removed"]==22
                and result["turn"]==9 and result["fields"]
                and exp["active"]["windows"][0]["before"]==exp["active"]["windows"][0]["after"],
                "unconfirmed_handoff")


def pair(group):
    samples=group["samples"]
    group.update(accepted=False,accepted_count=0,issues=[],verified_packs=[],checked_count=sum(s["checked"] for s in samples),
                 observed=sum(s["transition_observed"] for s in samples))
    packs=defaultdict(list)
    for sample in samples:
        sample.update(accepted=False,grade="red")
        sample.pop("mirror_sha256",None)
        packs[sample["scene"]["pack"]].append(sample)
    if not samples:
        return
    try:
        pred=group["predicate"]
        require(group["status"]=="sampled" and packs.keys()==set(fx.packs(pred)),"missing_spawn_boundary")
        for key,rows in packs.items():
            a,b=rows
            require({r["scene"]["owner"] for r in rows}=={1,2} and
                    all(r["scene"]["name"]==group["name"] for r in rows) and
                    dict(a["scene"],owner=1)==dict(b["scene"],owner=1),"different_spawn_scenes")
            for row in rows:
                _verify(row,pred)
            require(a["mirror_basis"]==b["mirror_basis"] and a["target"]==b["target"] and
                    dict(a["settlement"],withheld_sha256=None)==dict(b["settlement"],withheld_sha256=None),
                    "unconfirmed_spawn_mirror")
            group["verified_packs"].append(key)
        require(any(s["checked"] for s in samples),"no_observed_creation")
        for sample in samples:
            if sample["checked"]:
                sample.update(accepted=True,grade="yellow",mirror_sha256=sample["mirror_basis"])
        group.update(accepted=True,accepted_count=sum(s["accepted"] for s in samples))
    except fx.ERRORS as exc:
        group["issues"].append(str(exc) or "incomplete_spawn_proof")


def validate(sample,row):
    t=sample["target"]
    require(sample["accepted"] and sample["record_sha256"]==_stamp(sample) and t["event"] in fx.entries(row)
            and t["entry"]==row["entries"][t["event"]] and t["effect"] in row["dependencies"]
            and sample["scene"]["name"]==row["id"] and t["allowed"] and t["source"]==31
            and (not t["paid"] or sample["settlement"]["cost"]==row["cost"])
            and sample["difference"]["final_vs_control"] and sample["settlement"]["spawned"],
            "部署入口、输出实体或付款和记录不符")
