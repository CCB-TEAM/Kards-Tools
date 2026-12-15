"""Require two original programs, two withheld callbacks and complete polarity controls."""
from collections import defaultdict

from ..bytecode import require
from ..storage import digest
from ..turn_contexts.evidence import _difference, _normalize, _receipt
from ..turn_contexts.states import zone
from ..veteran_contexts.verification import _unit
from . import fixtures as fx, receipts, states


def _original(current, native, pred):
    """Do not silently take a successful branch from the old object-returning dispatcher."""
    require(digest(current["scene"])==digest(native["scene"]) and
            digest(current["initial"])==digest(native["initial"]), "different_unmodified_scene")
    result = dict(_receipt(native),legal=native["legal"],reason=native["reason"],
                  created=[r["unit"]["id"] for r in native["created"]],
                  same_final=digest(current["after"])==digest(native["after"]),
                  outputs=[o for o in native["outputs"] if o["fn"] in fx.FUNCTIONS])
    if pred["hand"]:
        require(digest(dict(current,requested=[],evidence=[]))==digest(native),
                "hand_execution_changed_by_observer")
    elif pred["family"]=="exile":
        require(not native["legal"] and not native["acted"] and not native["created"]
                and native["reason"]==("kredit 不足" if native["scene"]["pack"]=="short" else "no_legal_play_target")
                and all(r["actual"] is r["prior"] is r["use_field"] is False for r in native["exiles"]),
                "legacy_exile_ambiguous")
    elif pred["implicit"]:
        require(not result["outputs"],"unexpected_old_write")
    else:
        require(result["same_final"] and all(r["is_object"] and not r["is_integer"] for r in result["outputs"]),
                "different_old_board_state")
    return result


def _isolate(row, window, data, seed):
    """Record an unsupported slot assignment, retaining the observed position and original board."""
    case = row["scene"]
    setup = states.initial(row,data,seed)
    states._payment(setup,row,window,data["predicates"][case["name"]],data)
    (call,) = [v for v in row["receipts"] if v["fn"]==fx.BOARD]
    (record,) = row["checks"]
    (added,) = record["added"]
    card = added["unit"]
    place = card["zone"]
    before = [c["id"] for c in zone(window["before"],place)]
    after = [c["id"] for c in zone(window["after"],place)]
    flag, pos = call["inputs"][1],call["inputs"][6]
    require(place in (case["owner"]+4,7) and card["id"]==call["result"]==7001
            and record["previous_intact"] and added["returned"] and added["same"]
            and set(after)==set(before)|{7001} and len(after)==len(before)+1,"incomplete_conflict_record")
    if case["pack"].endswith("overflow"):
        require(len(before)==5, "missing_capacity_boundary")
        reason = "over_capacity"
    elif case["pack"].endswith("occupied"):
        require(0<=pos<len(before),"missing_slot_conflict")
        reason = "occupied_slot"
    else:
        require(case["pack"]=="unset_front" and flag is None,"missing_null_argument")
        reason = "front_argument_unassigned"
    return dict(reason=reason,zone=place,requested=pos,actual=card["slot"],flag=flag,before=before,after=after,
                included=False)


def _negative(scene):
    family, pack = scene["stimulus"], scene["pack"]
    return bool(pack=="short" or family in fx.TARGETS and pack in ("enemy","miss") or
                family in fx.SEARCH|{"remember","replace_hand"} and pack in ("empty","miss"))


def assess(scene, active, withheld, trials, originals, data, helpers, seed):
    first, control = active[0],withheld[0]
    result = dict(scene=scene,checked=False,accepted=False,complete=False,negative_verified=False,
                  transition_observed=False,isolated=False,grade="red",issues=[],ok=False,
                  output_verified=False,effect_verified=False,eligible=False,
                  experiment=dict(active=_receipt(first),control=_receipt(control),
                                  repeats=[digest(active[1]),digest(withheld[1])],
                                  trials=[digest(t) for t in trials],
                                  native_repeats=[digest(t) for t in originals]))
    try:
        pred = data["predicates"][scene["name"]]
        exp = result["experiment"]
        require(len(active)==len(withheld)==len(originals)==2 and
                exp["repeats"]==[digest(first),digest(control)]
                and exp["native_repeats"][0]==exp["native_repeats"][1]
                and (not trials or len(trials)==3 and digest(trials[0])==digest(trials[2])),
                "unstable_summon")
        window = receipts.inspect(first,scene,data)
        baseline = receipts.inspect(control,dict(scene,enabled=False),data)
        require(all(digest(first[k])==digest(control[k]) for k in
                    ("initial","before","target_queries","exiles","setup","actions","allowed","rejected","legal"))
                and (window is None)==(baseline is None), "different_admission")
        if window:
            require(window["start"]==baseline["start"] and digest(window["before"])==digest(baseline["before"])
                    and first["trace"][:window["start"]]==control["trace"][:baseline["start"]],
                    "different_entry_state")
            result["transition_observed"]=digest(window["before"])!=digest(window["after"])
        for i,row in enumerate((first,control)):
            exp["native_control" if i else "native"]=_original(row,originals[0][i],pred)
            exp["control_returns" if i else "returns"]=receipts.repair(row,[t[i] for t in trials],data,helpers)
        ordinary = states.settle(control,baseline,data,seed)
        require(not ordinary["generated"] and not ordinary["discarded"] and not ordinary["hits"],
                "unwithheld_effect")
        if scene["pack"] in fx.QUARANTINE:
            quarantine = _isolate(first,window,data,seed)
            result.update(isolated=True,exclusion=quarantine,issues=[quarantine["reason"]])
            return result
        outcome = states.settle(first,window,data,seed)
        negative = _negative(scene)
        require(outcome["cost"]==ordinary["cost"] and bool(outcome["generated"]) is not negative
                and not (negative and (outcome["discarded"] or outcome["hits"])), "unexpected_boundary_result")
        states_seen = [first["initial"],first["before"],first["after"],control["after"]]
        if window:
            states_seen += [window["before"],window["after"]]
        if not negative:
            result["difference"]=dict(in_window=_difference(window["before"],window["after"]),
                                      final_vs_control=_difference(control["after"],first["after"]))
            require(result["difference"]["in_window"] and result["difference"]["final_vs_control"]
                    and result["transition_observed"] and all(
                        _unit(first["after"],g["id"])["name"]==g["key"] and
                        g["id"] not in control["after"]["battle"] for g in outcome["generated"]),
                    "unattributed_instance")
        result.update(checked=not negative,complete=True,negative_verified=negative,
                      mirror_basis=digest([_normalize(dict(s,restrictions=[]),scene) for s in states_seen]),
                      settlement=dict(outcome,withheld_sha256=ordinary["final_sha256"]),
                      target=dict(source=31,event=scene["event"],entry=pred["entry"],pc=pred["pc"],
                                  pin=pred["pin"],slot=pred["slot"],
                                  start=window["start"] if window else None,end=window["end"] if window else None))
    except fx.ERRORS as exc:
        result["issues"].append(str(exc) or "unbound_spawn")
    return result


def _verify_receipt(row, pred, cost):
    scene, action, target = row["scene"],row["settlement"],row["target"]
    negative = _negative(scene)
    exp = row["experiment"]
    require(row["complete"] and not row["issues"] and not row["isolated"] and row["mirror_basis"] and
            row["checked"] is not negative and row["negative_verified"] is negative and
            scene["enabled"] and scene["stimulus"]==pred["family"] and
            exp["repeats"]==[exp["active"]["sha256"],exp["control"]["sha256"]]
            and len(exp["native_repeats"])==2 and exp["native_repeats"][0]==exp["native_repeats"][1]
            and (not exp["trials"] or len(exp["trials"])==3 and exp["trials"][0]==exp["trials"][2])
            and exp["active"]["before_sha256"]==exp["control"]["before_sha256"]==action["before_sha256"]
            and exp["active"]["after_sha256"]==action["final_sha256"]
            and exp["control"]["after_sha256"]==action["withheld_sha256"],"invalid_summon_evidence")
    denied = scene["pack"]=="short" or pred["family"] in fx.TARGETS and scene["pack"] in ("enemy","miss")
    require(action["cost"]==(0 if denied else cost) and (target["start"] is None)==denied
            and bool(action["generated"]) is not negative,"wrong_payment_or_creation")
    if negative:
        return
    require(row["transition_observed"] and target["source"]==31 and scene["event"]==target["event"]==fx.PLAY
            and target["entry"]==pred["entry"] and target["pc"]==pred["pc"]
            and target["pin"]==pred["pin"] and target["slot"]==pred["slot"]
            and target["start"]<target["end"] and action["window_before"]!=action["window_after"]
            and action["final_sha256"]!=action["withheld_sha256"]
            and row["difference"]["in_window"] and row["difference"]["final_vs_control"],
            "unobserved_play")
    for i,g in enumerate(action["generated"]):
        require(g["id"]==7001+i and g["key"] in action["dependencies"] and g["cause"]==31 and
                g["integer_readback"] is True and g["param"]==target["pin"] and g["pc"]==target["pc"]
                and g["slot_name"]==target["slot"] and target["start"]<g["position"]<=g["end"]<=target["end"]
                and g["zone"] in ((scene["owner"]+2,) if pred["hand"] else (scene["owner"]+4,7))
                and 0<=g["slot"]<(9 if pred["hand"] else 5)
                and g["method"]==(None if pred["hand"] else 6 if pred["entry_flag"] else 3),
                "unverified_generated_identity")
        for difference in row["difference"].values():
            old,new = difference["units"][str(g["id"])]["existence"]
            require(old is None and new["owner"]==scene["owner"] and
                    (new["id"],new["name"],new["zone"],new["slot"])==(g["id"],g["key"],g["zone"],g["slot"]),
                    "generator_not_attributed")


def pair(group):
    cases = group["samples"]
    by_pack = defaultdict(list)
    group.update(accepted=False,accepted_count=0,issues=[],verified_packs=[],excluded=[],
                 observed=sum(r["transition_observed"] for r in cases),checked_count=sum(r["checked"] for r in cases))
    for r in cases:
        r.update(accepted=False,grade="red")
        r.pop("mirror_sha256",None)
        by_pack[r["scene"]["pack"]].append(r)
    if not cases:
        return
    try:
        pred = group["predicate"]
        cost = group["current_cost"]
        require(group["status"]=="sampled" and sorted(by_pack)==sorted(fx.packs(pred,cost)), "missing_summon_boundary")
        for pack, entries in by_pack.items():
            one,two = entries
            require({r["scene"]["owner"] for r in entries}=={1,2} and
                    all(r["scene"]["name"]==group["name"] for r in entries)
                    and dict(one["scene"],owner=1)==dict(two["scene"],owner=1),"missing_summon_mirror")
            if pack in fx.QUARANTINE:
                require(all(r["isolated"] and not r["complete"] and not r["checked"]
                            and not r["exclusion"]["included"] and r["issues"]==[r["exclusion"]["reason"]]
                            for r in entries),"missing_quarantine_record")
                group["excluded"].append(pack)
                continue
            for r in entries:
                _verify_receipt(r,pred,cost)
            require(one["mirror_basis"]==two["mirror_basis"] and
                    all(digest(one["settlement"][key])==digest(two["settlement"][key]) for key in
                        ("cost","selected","pool","rng","discarded","hits","dependencies","steps")),
                    "unmatched_mirrors")
            group["verified_packs"].append(pack)
        if pred["family"] in ("infantry","destruction"):
            identities = [by_pack[p][0]["settlement"]["discarded"] for p in ("normal","reversed","insertion")]
            require(identities==[[71],[63],[63 if pred["family"]=="infantry" else 71]],
                    "unverified_same_name_discard")
        for r in cases:
            if r["checked"]:
                r.update(accepted=True,grade="yellow",mirror_sha256=r["mirror_basis"])
        group.update(accepted=True,accepted_count=sum(r["accepted"] for r in cases))
    except fx.ERRORS as exc:
        group["issues"].append(str(exc) or "incomplete_controls")
