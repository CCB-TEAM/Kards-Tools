"""Attribute only the extra result of a real response callback to the candidate."""
from collections import defaultdict

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.evidence import _difference, _normalize, _receipt
from . import fixtures as fx, receipts, settlement


DENIED={"miss","short","too_strong"}
NEGATIVE=DENIED|{"decline","decline_second"}
EXCLUSION="zero_id_fell_back_to_source"


def _native(row,prior,pred):
    require(prior["scene"]==row["scene"] and digest(prior["initial"])==digest(row["initial"])
            and digest(prior["before"])==digest(row["before"]) and prior["acted"]==row["acted"]
            and digest(prior["replies"])==digest(row["replies"]),"different_native_scene")
    result=dict(_receipt(prior),same_final=digest(row["after"])==digest(prior["after"]),
                created=[r["unit"]["id"] for r in prior["created"]],
                outputs=[o for o in prior["outputs"] if o["fn"]==fx.BOARD])
    if not row["checks"]:
        require(digest(prior)==digest(row),"unstaged_path_changed")
    elif pred["spawn"]["implicit"]:
        require(not result["outputs"],"unexplained_legacy_output")
    else:
        output,=result["outputs"]
        require(result["same_final"] and output["is_object"] and not output["is_integer"],"changed_native_spawn")
    return result


def _stamp(row):
    return digest({k:row[k] for k in ("scene","experiment","settlement","target","mirror_basis",
                                     "difference","checked","negative_verified","transition_observed","isolated")})


def assess(scene, active, withheld, trials, originals, data, helpers, seed):
    first,control=active[0],withheld[0]
    result=dict(scene=scene,checked=False,accepted=False,complete=False,negative_verified=False,difference={},
                transition_observed=False,isolated=False,grade="red",issues=[],ok=False,
                output_verified=False,effect_verified=False,eligible=False,
                experiment=dict(active=_receipt(first),control=_receipt(control),
                                repeats=[digest(active[1]),digest(withheld[1])],
                                trials=[digest(t) for t in trials],native_repeats=[digest(t) for t in originals]))
    try:
        pred=data["predicates"][scene["name"]]
        exp=result["experiment"]
        require(len(active)==len(withheld)==len(originals)==2 and exp["repeats"]==[digest(first),digest(control)]
                and exp["native_repeats"][0]==exp["native_repeats"][1]
                and (not trials or len(trials)==3 and digest(trials[0])==digest(trials[2])),"unstable_hand_reply")
        windows=receipts.inspect(first,scene,data)
        controls=receipts.inspect(control,dict(scene,enabled=False),data)
        require(all(digest(first[k])==digest(control[k]) for k in
                    ("initial","before","target_queries","setup","actions","allowed","rejected","legal","acted"))
                and bool(windows)==bool(controls) and first["replies"][:1]==control["replies"],
                "different_play_or_request")
        if windows:
            w,b=windows[0],controls[0]
            require(w["start"]==b["start"] and digest(w["before"])==digest(b["before"])
                    and first["trace"][:w["start"]]==control["trace"][:b["start"]],"different_reply_state")
            result["transition_observed"]=digest(w["before"])!=digest(w["after"])
        for i,row in enumerate((first,control)):
            exp["native_control" if i else "native"]=_native(row,originals[0][i],pred)
            exp["control_returns" if i else "returns"]=receipts.repair(row,[t[i] for t in trials],data,helpers)
        ordinary=settlement.Check(control,data,seed).verify()
        actual=settlement.Check(first,data,seed).verify()
        require(ordinary["cost"]==actual["cost"] and actual["replies"][:1]==ordinary["replies"]
                and ordinary["drawn"]==actual["drawn"] and not ordinary["discarded"]
                and not ordinary["price"] and all(not g["board"] for g in ordinary["generated"]),
                "different_baseline")
        if windows:
            result["difference"]=dict(in_window=_difference(w["before"],w["after"]),
                                      final_vs_control=_difference(control["after"],first["after"]))
            require(result["difference"]["in_window"] and result["difference"]["final_vs_control"]
                    and result["transition_observed"],"no_reply_effect")
        else:
            require(digest(first["after"])==digest(control["after"]),"effect_without_reply")
        seen=[first["initial"],first["before"],first["after"],control["after"]]
        seen.extend(s for q in windows for s in (q["before"],q["after"]))
        negative=scene["pack"] in NEGATIVE
        isolated=scene["pack"]=="empty"
        result.update(complete=not isolated,checked=not (negative or isolated),negative_verified=negative,
                      isolated=isolated,mirror_basis=digest([_normalize(dict(s,restrictions=[]),scene) for s in seen]),
                      settlement=dict(actual,withheld_sha256=ordinary["final_sha256"],
                                      withheld_generated=[g["id"] for g in ordinary["generated"]]),
                      target=dict(source=31,event=scene["event"],entry=pred["entry"],play=pred["play"],pc=pred["pc"],
                                  pin=pred["output"]["param"],slot=pred["output"]["slot"],
                                  start=windows[0]["start"] if windows else None,
                                  end=windows[0]["end"] if windows else None))
        if isolated:
            result.update(issues=[EXCLUSION],exclusion=dict(included=False,reason=EXCLUSION,
                          argument=0,subject=31,actual=actual["generated"][0]["key"]))
        result["record_sha256"]=_stamp(result)
    except fx.ERRORS as exc:
        result["issues"].append(str(exc) or "unbound_response")
    return result


def _verify(row,pred,cost):
    scene=row["scene"]
    pack=scene["pack"]
    isolated=pack=="empty"
    negative=pack in NEGATIVE
    denied=pack in DENIED
    require(row["complete"] is not isolated and row["isolated"] is isolated and row["negative_verified"] is negative
            and row["checked"] is (not (isolated or negative)) and scene["enabled"]
            and row["issues"]==([EXCLUSION] if isolated else []) and row["mirror_basis"]
            and scene["stimulus"]==pred["family"] and row["record_sha256"]==_stamp(row),"incomplete_hand_response")
    exp=row["experiment"]
    out=row["settlement"]
    entry=row["target"]
    require(exp["repeats"]==[exp["active"]["sha256"],exp["control"]["sha256"]]
            and len(exp["native_repeats"])==2 and exp["native_repeats"][0]==exp["native_repeats"][1]
            and (not exp["trials"] or len(exp["trials"])==3 and exp["trials"][0]==exp["trials"][2])
            and exp["active"]["before_sha256"]==exp["control"]["before_sha256"]==out["before_sha256"]
            and exp["active"]["after_sha256"]==out["final_sha256"]
            and exp["control"]["after_sha256"]==out["withheld_sha256"] and out["cost"]==(0 if denied else cost)
            and out["slots"]==cost-int(pack=="short") and scene["picks"]==fx.packs(pred)[pack]
            and len(out["replies"])==(0 if denied else len(scene["picks"])), "invalid_hand_receipts")
    if isolated:
        require(row["exclusion"]==dict(included=False,reason=EXCLUSION,argument=0,subject=31,actual=scene["name"])
                and out["replies"][0]["selected"]==0 and out["generated"][0]["key"]==scene["name"],
                "unconfirmed_null_selection")
        return
    if negative:
        require(not out["replies"] if denied else out["replies"][-1]["declined"],"missing_negative_control")
        return
    require(out["replies"] and row["transition_observed"] and entry["source"]==31
            and entry["event"]==scene["event"]==fx.ANSWER and entry["entry"]==pred["entry"]
            and entry["pc"]==pred["pc"] and entry["play"]==pred["play"] and not out["pending"]
            and entry["pin"]==pred["output"]["param"] and entry["slot"]==pred["output"]["slot"]
            and entry["start"]<entry["end"] and out["window_before"]!=out["window_after"]
            and out["final_sha256"]!=out["withheld_sha256"] and row["difference"]["in_window"]
            and row["difference"]["final_vs_control"],"unobserved_hand_effect")
    hand=pred["selector"]==fx.HAND
    require(out["withheld_generated"]==([] if hand else [7001]),"misattributed_develop")
    for i,q in enumerate(out["replies"]):
        require(not q["declined"] and q["pick"]==scene["picks"][i] and q["pick"]>=0
                and q["selected"]==q["candidates"][q["pick"]]>0 and q["name"] in out["dependencies"]
                and q["event_target"]==(q["selected"] if hand else 7001+i),"wrong_selected_instance")
        if not hand:
            require(q["candidates"]==q["shuffled"][:3] and sorted(q["shuffled"])==sorted(q["pool"])
                    and out["generated"][i]["id"]==q["event_target"]
                    and out["generated"][i]["key"]==q["name"],"different_selected_template")
    if pred["stages"]>1:
        require(len(out["generated"])==2 and "7002" in row["difference"]["final_vs_control"]["units"]
                and row["difference"]["in_window"]["queued"]==[[],[31]],"second_offer_not_attributed")


def pair(group):
    samples=group["samples"]
    by_pack=defaultdict(list)
    group.update(accepted=False,accepted_count=0,issues=[],verified_packs=[],excluded=[],
                 observed=sum(r["transition_observed"] for r in samples),checked_count=sum(r["checked"] for r in samples))
    for row in samples:
        row.update(accepted=False,grade="red")
        row.pop("mirror_sha256",None)
        by_pack[row["scene"]["pack"]].append(row)
    if not samples:
        return
    try:
        pred=group["predicate"]
        require(group["status"]=="sampled" and sorted(by_pack)==sorted(fx.packs(pred)), "missing_reply_boundary")
        for pack,pair in by_pack.items():
            a,b=pair
            require({r["scene"]["owner"] for r in pair}=={1,2}
                    and all(r["scene"]["name"]==group["name"] for r in pair)
                    and dict(a["scene"],owner=1)==dict(b["scene"],owner=1),"missing_hand_mirror")
            for row in pair:
                _verify(row,pred,group["current_cost"])
            require(a["mirror_basis"]==b["mirror_basis"] and all(
                digest(a["settlement"][k])==digest(b["settlement"][k]) for k in
                ("cost","replies","discarded","drawn","price","dependencies","steps")),"unmatched_hand_mirrors")
            group["excluded" if a["isolated"] else "verified_packs"].append(pack)
        if pred["family"]=="enemy_hand":
            cases=[by_pack[f"duplicate_{i}"][0]["settlement"] for i in range(3)]
            require({r["replies"][0]["selected"] for r in cases}=={80,81,82} and
                    all(r["discarded"]==[80 if r["replies"][0]["selected"]==82 else r["replies"][0]["selected"]]
                        for r in cases),"same_name_identity_unchecked")
        for row in samples:
            if row["checked"]:
                row.update(accepted=True,grade="yellow",mirror_sha256=row["mirror_basis"])
        group.update(accepted=True,accepted_count=sum(r["accepted"] for r in samples))
    except fx.ERRORS as exc:
        group["issues"].append(str(exc) or "incomplete_hand_boundary")


def validate(sample,row):
    entry,out=sample["target"],sample["settlement"]
    require(entry["event"]==fx.ANSWER and entry["entry"]==row["entries"][fx.ANSWER]
            and entry["play"]==row["entries"][fx.PLAY] and entry["source"]==31
            and sample["scene"]["selector"] in row["dependencies"] and sample["scene"]["name"]==row["id"]
            and sample["record_sha256"]==_stamp(sample) and not sample["isolated"] and out["cost"]==row["cost"]
            and out["replies"] and all(r["event_target"] and r["selected"] and not r["declined"] for r in out["replies"])
            and not out["pending"] and out["final_sha256"]!=out["withheld_sha256"],"手牌应答与实际结算不符")
