"""Compare isolated callback windows, including overlapping entry and direct-play bodies."""
from collections import defaultdict

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.evidence import _difference,_normalize,_receipt
from . import fixtures as fx,receipts,settlement


def _stamp(sample):
    return digest({k:sample[k] for k in ("scene","experiment","target","settlement","difference","mirror_basis",
                                        "complete","checked","transition_observed","negative_verified")})


def _verify_arm(scene,arm,data,helpers,seed):
    rows,trials,registration=arm
    row=rows[0]
    require(len(rows)==2 and digest(row)==digest(rows[1])==digest(registration),"unstable_or_registration_sensitive")
    plan=receipts.inspect(row,scene,data)
    proof=receipts.repair(row,trials,data,helpers)
    result=settlement.Check(row,data,seed).verify(plan)
    record=dict(_receipt(row),repeat=digest(rows[1]),registration=digest(registration),
                trials=[digest(t) for t in trials],returns=proof,
                callbacks=[dict(source=e["source"],event=e["event"],ran=e["enabled"]) for e in plan],
                windows=[dict(name=w["name"],start=w["start"],end=w["end"],
                              before=digest(w["before"]),after=digest(w["after"])) for w in row["windows"]])
    return row,result,record


def _inert(pack):
    return pack.split(":")[-1] not in {"normal","reversed","split_line","lower"}


def assess(scene,arms,data,helpers,seed):
    exp=dict(active=_receipt(arms[0][0][0]),control=_receipt(arms[1][0][0]))
    sample=dict(scene=scene,checked=False,accepted=False,complete=False,negative_verified=False,difference={},
                transition_observed=False,grade="red",issues=[],ok=False,output_verified=False,
                effect_verified=False,eligible=False,experiment=exp)
    try:
        name=scene["name"]
        pred=data["predicates"][name]
        keys=["active","control"]+(["entry_only","play_only"] if scene["mode"]=="joint" else [])
        raw,results={},{}
        for i,(key,arm) in enumerate(zip(keys,arms,strict=True)):
            case=dict(scene,enabled=i%2==0,mode="split" if i>=2 else scene["mode"])
            row,result,record=_verify_arm(case,arm,data,helpers,seed)
            raw[key],results[key],exp[key]=row,result,record
        main,control=raw["active"],raw["control"]
        exp["repeats"]=[exp[k]["repeat"] for k in keys[:2]]
        actual,held=results["active"],results["control"]
        for key in keys[1:]:
            other=raw[key]
            require(all(digest(main[k])==digest(other[k]) for k in
                    ("initial","before","templates","actions","attached","moved","acted","reason","legal")) and
                    len(main["windows"])==len(other["windows"]) and actual["cost"]==results[key]["cost"],
                    "different_preconditions")
            if main["windows"]:
                a,b=main["windows"][0],other["windows"][0]
                require(a["start"]==b["start"] and digest(a["before"])==digest(b["before"])
                        and main["trace"][:a["start"]]==other["trace"][:b["start"]],"different_callback_start")
            if key in ("entry_only","play_only"):
                require(digest(main["after"])==digest(other["after"]) and actual["upgraded"]==results[key]["upgraded"]
                        and actual["actions"]==results[key]["actions"],"alternate_entry_diverged")
        if main["windows"]:
            first,last=main["windows"][0],main["windows"][-1]
            sample["difference"]=dict(in_window=_difference(first["before"],last["after"]),
                                      final_vs_control=_difference(control["after"],main["after"]))
            require(sample["difference"]["in_window"]==sample["difference"]["final_vs_control"],
                    "different_final_attribution")
        else:
            require(digest(main["after"])==digest(control["after"]),"change_after_denial")
        states=[main["initial"],main["before"],main["after"],control["after"]]
        states.extend(s for key in keys for w in raw[key]["windows"] for s in (w["before"],w["after"]))
        held_effect=[effect for effect in held["effect_writes"] if effect[0]==31]
        relevant=[effect for effect in actual["effect_writes"] if effect[0]==31]
        changed=bool(relevant)
        require(changed is not _inert(scene["pack"]) and not held_effect and
                (not changed or sample["difference"]["in_window"] and actual["final_sha256"]!=held["final_sha256"]),
                "no_attributable_change")
        sample.update(complete=True,checked=changed,negative_verified=not changed,transition_observed=changed,
                      mirror_basis=digest([_normalize(dict(s,restrictions=[]),scene) for s in states]),
                      settlement=dict(actual,withheld_sha256=held["final_sha256"],held_cost=held["cost"],
                                      other_upgraded=held["upgraded"],other_writes=held["effect_writes"]),
                      target=dict(source=31,event=scene["event"],entry=pred["entries"][scene["event"]],
                                  subject=scene["dealer"],method=None if scene["event"]==fx.OBSERVE else 1,
                                  pc=pred["pc"],output=pred["slot"],allowed=main["legal"],effect=pred["effect"],
                                  joint=scene["mode"]=="joint",alias=pred.get("alias"),
                                  synthetic_grant=pred["family"]=="headquarters_tag",reason=main["reason"]))
        sample["record_sha256"]=_stamp(sample)
    except fx.ERRORS as exc:
        sample["issues"].append(str(exc) or "unbound_entry_observer")
    return sample


def _verify(sample,pred):
    s,t,r,e=(sample[k] for k in ("scene","target","settlement","experiment"))
    negative=_inert(s["pack"])
    event,pack=fx.packs(pred)[s["pack"]]
    short=pack=="short"
    joint=pred["family"]=="low_cap"
    require(sample["complete"] and not sample["issues"] and sample["record_sha256"]==_stamp(sample)
            and sample["negative_verified"] is negative and sample["checked"] is not negative
            and sample["transition_observed"] is not negative and s["stimulus"]==pred["family"]
            and t["effect"]==pred["effect"] and t["event"]==s["event"]==event
            and t["entry"]==pred["entries"][event] and t["pc"]==pred["pc"] and
            t["output"]==pred["slot"] and t["joint"] is joint and t["alias"]==pred.get("alias")
            and t["source"]==31 and t["subject"]==r["actor"]==s["dealer"]
            and t["method"]==(None if event==fx.OBSERVE else 1)
            and t["synthetic_grant"] is (pred["family"]=="headquarters_tag")
            and t["allowed"] is not short and bool(t["reason"])==short,"untrusted_entry")
    require(s["slots"]==r["credits_before"]==r["price"]-r["discount"]-int(short)
            and r["discount"]==s["discount"] and 0<=s["slots"]<=s["cap"]
            and r["cost"]==r["held_cost"]==r["credits_before"]-r["credits_after"]==
                (0 if short else s["slots"]) and r["giver"]==s["adjacent"] and r["tag"]==s["tag"] and
            set(r["dependencies"])=={v["name"] for v in s["entities"]}, "unconfirmed_observer_payment")
    require(e["repeats"]==[e["active"]["sha256"],e["control"]["sha256"]]
            and e["active"]["after_sha256"]==r["final_sha256"]
            and e["control"]["after_sha256"]==r["withheld_sha256"], "wrong_primary_comparison")
    masks={"active":[True],"control":[False]} if not joint else {
        "active":[True,True],"control":[False,False],"entry_only":[True,False],"play_only":[False,True]}
    for k,mask in masks.items():
        arm=e[k]
        require(arm["sha256"]==arm["repeat"]==arm["registration"]
                and arm["before_sha256"]==e["active"]["before_sha256"]
                and (arm["after_sha256"]==r["withheld_sha256"] if k=="control" else
                     arm["after_sha256"]==r["final_sha256"]) and (not arm["trials"] or len(arm["trials"])==3
                and arm["trials"][0]==arm["trials"][2]) and (not arm["missing"] or arm["trials"])
                and [v["fn"] for v in arm["missing"]]==[v["fn"] for v in arm["returns"]]
                and [v["end"]>v["start"] for v in arm["windows"]]==([] if short else mask)
                and [v["name"] for v in arm["windows"]]==([] if short else [event]+([fx.PLAY] if joint else [])),
                "unverified_entry_arm")
    own=[w for w in r["effect_writes"] if w[0]==31]
    require([w for w in r["effect_writes"] if w[0]!=31]==r["other_writes"] and
            bool(own) is not negative,"attribution_mismatch")
    if negative:
        require(not (r["upgraded"] or r["suppressed"] or r["attack"] or r["defense"] or r["drawn"]),
                "unexpected_boundary_effect")
        return
    changed=sample["difference"]["final_vs_control"]
    require(changed and changed==sample["difference"]["in_window"] and r["final_sha256"]!=r["withheld_sha256"],
            "no_extra_change")
    units=changed["units"]
    if pred["effect"]==fx.MAKE:
        require(r["upgraded"]==([s["dealer"],22 if s["dealer"]==31 else 31] if not joint else [31]) and
                r["other_upgraded"]==([] if joint else [22]) and units.keys()=={"31"} and
                units["31"]["flag"]==[False,True] and "Veteran" in units["31"]["words"][1]
                and own==[[31,fx.MAKE,[31,None],None]]*(2 if joint else 1),"wrong_veteran_identity")
        if joint:
            require(r["discount"]>0 and s["cap"]<pred["limit"] and
                    e["active"]["windows"][1]["before"]==e["active"]["windows"][1]["after"] and
                    all(len(e[k]["returns"])==1 for k in ("entry_only","play_only")),"unresolved_shared_entry")
    elif pred["effect"]==fx.SUPPRESS:
        ids=receipts.board(s)
        require(len(ids)>pred["cap"] and r["suppressed"]==ids and set(units)==set(map(str,ids))
                and all(u["is_suppressed"]==[False,True] for u in units.values())
                and own==[[31,fx.SUPPRESS,[ids,31,None],None]],"different_suppression_set")
    elif pred["effect"]==fx.CHANGE:
        deck=[u["id"] for u in s["entities"] if u["zone"]=="deck"]
        require(r["drawn"]==deck[:1] and changed["deck"]==[deck,deck[1:]] and
                changed["hq"]==[[20,20],[20+pred["gain"],20]] and r["defense"]==pred["gain"] and
                own[-1][1]==fx.DRAW and own[-1][3]==deck[:1],"unconfirmed_top_draw")
    else:
        require(r["tag"]==pred["tag"] and r["giver"]==31 and r["attack"]==r["defense"]==pred["gain"] and
                [w[1] for w in own]==[fx.ATTACK,fx.CHANGE] and all(w[2][0]==22 for w in own)
                and all(b-a==pred["gain"] for a,b in units["22"].values()),"unknown_buff_owner")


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
        require(group["status"]=="sampled" and packs.keys()==fx.packs(pred).keys(),"incomplete_boundary")
        for key,rows in packs.items():
            a,b=rows
            require({r["scene"]["owner"] for r in rows}=={1,2} and
                    all(r["scene"]["name"]==group["name"] for r in rows)
                    and dict(a["scene"],owner=1)==dict(b["scene"],owner=1),"different_observer_scenes")
            for row in rows:
                _verify(row,pred)
            require(a["mirror_basis"]==b["mirror_basis"] and a["target"]==b["target"] and
                    all(a["settlement"][k]==b["settlement"][k] for k in
                        ("actor","cost","dependencies","upgraded","suppressed","drawn","templates","actions")),
                    "unconfirmed_mirror")
            group["verified_packs"].append(key)
        for sample in samples:
            if sample["checked"]:
                sample.update(accepted=True,grade="yellow",mirror_sha256=sample["mirror_basis"])
        group.update(accepted=True,accepted_count=sum(s["accepted"] for s in samples))
    except fx.ERRORS as exc:
        group["issues"].append(str(exc) or "incomplete_observer_proof")


def validate(sample,row):
    t=sample["target"]
    require(sample["accepted"] and sample["record_sha256"]==_stamp(sample) and t["event"] in fx.entries(row)
            and t["entry"]==row["entries"][t["event"]] and t["effect"] in row["dependencies"] and
            (not t["joint"] or t["alias"]==row["entries"][fx.PLAY])
            and sample["scene"]["name"]==row["id"] and t["allowed"] and t["source"]==31
            and sample["settlement"]["cost"]>0 and sample["difference"]["final_vs_control"],
            "观察事件和实付结算不符")
