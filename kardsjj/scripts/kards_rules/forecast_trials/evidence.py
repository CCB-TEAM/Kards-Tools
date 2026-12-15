"""Compare execution, withheld response and muted subscriber from the same state."""
from collections import defaultdict
from copy import deepcopy

from ..bytecode import require
from ..storage import digest
from .fixtures import HAND, ATTACK, OBSERVE, FUNCTION, arms


def _by_id(frame):
    found = {x["id"]:x for x in frame["cards"]}
    require(len(found)==len(frame["cards"]), "duplicate_weather_instance")
    return found


def _hand(side):
    return "HandLeft" if side==1 else "HandRight"


def _base(t, data, r):
    before,after = r["before"],r["after"]
    require(r["trial"]==t and not r["error"] and r["count"]==len(data["entries"]) and not r["waiting"]
            and not any(r[k] for k in ("faults","diagnostics","unsupported","unresolved","ranges"))
            and before["seed"]==after["seed"] and before["cursor"]==after["cursor"]==0, "weather_incomplete")
    key = t["id"]
    actor = data["meta"][key]
    entry = data["entry_map"][key]
    active = "left" if t["owner"]==1 else "right"
    cost = entry["cost" if t["event"]==HAND else "operation_cost"]
    unit = _by_id(before)[31]
    require(cost==r["cost"] and cost>0 and before[active]==cost-int(t["short"])
            and before["seed"]==t["seed"] & 0xffffffff and unit["owner"]==t["owner"] and unit["name"]==key
            and t["event"]==actor["event"] and
            (unit["zone"]==_hand(t["owner"]) if t["event"]==HAND else unit["zone"].startswith("BoardHq")),
            "weather_cost_or_identity")
    unread = set(actor["unread"])
    if t["observer"]:
        unread.update(data["meta"][t["observer"]]["unread"])
    require(all(any(w.strip()==f"[!] {fn} 返回 null，输出槽未写入" for fn in unread)
                for w in r["warnings"]), "weather_output_missing")
    require(not r["queue"] and r["capacity"]==sum(
        u["zone"]==_hand(t["owner"]) and u["id"] not in r["excluded"] for u in after["cards"]),
        "weather_capacity")
    if t["short"]:
        require(not r["played"] and before==after and not any(r[k] for k in
                ("picks","completions","offers","executed","watch_steps","moves","creations","entries","writes",
                 "last_pick")) and r["reason"], "weather_invalid_payment")
        return
    require(r["played"] and after[active]==0 and r["allowed"] is not False and r["can"] is not False
            and r["entries"].count(dict(source=31,name=t["event"]))==1
            and r["executed"].count(actor["pc"])==1, "weather_entry")
    writes = [w for w in r["writes"] if w["fn"]==FUNCTION]
    require(len(writes)==1 and writes[0]["index"]==actor["pc"] and writes[0]["source"]==31
            and writes[0]["slot"]==actor["slot"] and writes[0]["written"]
            and FUNCTION in actor["unread"], "weather_return_slot")
    require(len(r["offers"])==1, "weather_offer_count")
    offer, = r["offers"]
    order = data["offer"]["order"]
    require(offer["source"]==31 and offer["index"]==t["index"]
            and [x["name"] for x in offer["options"]]==order and all(
                x["owner"]==t["owner"] and x["id"]==0 and x["zone"]=="NotAvailable" and x["cost"]==0
                for x in offer["options"]), "weather_offer_mismatch")
    if not 0<=t["index"]<len(order):
        require(offer["selected"] is None and not r["last_pick"] and not r["creations"] and not r["picks"]
                and not r["completions"] and not r["watch_steps"] and
                all(v["name"]!=OBSERVE for v in r["entries"]), "weather_unrequested_pick")
        return
    name = order[t["index"]]
    require(offer["selected"]==name and
            r["last_pick"]==dict(selecting_card_id=31,chosen_name=name,index=t["index"],
                                 code=data["entry_map"][name]["import_id"])
            and r["picks"]==[dict(source=31,name=name,owner=t["owner"])]
            and len(r["creations"])==1,"weather_pick")
    made, = r["creations"]
    uid = made["id"]
    require(uid>0 and uid not in _by_id(before) and _by_id(after).get(uid)==made and
            made["name"]==name and made["owner"]==t["owner"] and made["zone"]==_hand(t["owner"])
            and made["cost"]==0 and made["slot"]>=0 and
            r["completions"]==[dict(source=31,created=uid,name=None if t["variant"]=="no_forecast_tag"
                                     else OBSERVE)] and
            r["excluded"]==([] if t["variant"]=="no_autoplay" else [uid]), "weather_wrong_location")


def _subscriber(t, data, active, muted, *, autoplay):
    key = t["observer"] or t["id"]
    name = data["meta"][key].get("observer")
    source = 32 if t["observer"] else 31
    seen = [q for q in active["entries"] if q["name"]==OBSERVE]
    expected = [dict(source=source,name=OBSERVE)] if name else []
    require(seen==expected and not any(q["name"]==OBSERVE for q in muted["entries"])
            and not muted["watch_steps"], "weather_event_count")
    if t["observer"]:
        pos = data["programs"][key]["entrypoints"][OBSERVE]
        require(active["watch_steps"].count(pos)==1 and
                active["entries"].index(expected[0])>active["entries"].index(dict(source=31,name=t["event"])),
                "weather_observer_entry")
    predicted = deepcopy(muted["after"])
    fields = _by_id(predicted)
    changes = []
    if name and not t["foreign"]:
        if name=="draw_one":
            side = t["owner"]
            top = fields[side*10+5]
            require(top["zone"]==("DeckLeft" if side==1 else "DeckRight") and top["slot"]==0,
                    "weather_deck_head")
            # Capacity is conditional on the provisional autoplay tag. A repeated
            # location number is not evidence of an unambiguous hand order.
            top.update(zone=_hand(side),slot=sum(c["zone"]==_hand(side) for c in fields.values())-int(autoplay))
            changes = [top["id"]]
        elif name=="other_allies":
            for unit in fields.values():
                if (unit["id"]!=source and unit["name"]!="fixture_hq" and unit["owner"]==t["owner"]
                        and unit["zone"].startswith("BoardHq")):
                    changes.append(unit["id"])
                    for f in ("attack","defense","max_defense"):
                        unit[f] += 1
        else:
            raise ValueError("weather_observer_unspecified")
        require(changes, "weather_missing_observer_effect")
    if t["observer"]:
        for pc in data["meta"][key]["effects"].values():
            require(active["watch_steps"].count(pc)==len(changes), "weather_observer_execution")
    require(predicted==active["after"], "weather_observer_result")
    return name,changes


def _contrast(trial, data, results):
    a,c,m,p,n = results
    require(all(r["before"]==a["before"] for r in results),"weather_start_changed")
    for t,r in zip(arms(trial),results,strict=True):
        _base(t,data,r)
    settlement = dict(cost=a["cost"], steps=len(a["executed"]), trigger_steps=len(a["watch_steps"]),
                      offered=[q["name"] for q in a["offers"][0]["options"]] if a["offers"] else [],
                      choice=None, changes=[], observer=None, weather=None, before=digest(a["before"]),
                      active=digest(a["after"]), control=digest(c["after"]), muted=digest(m["after"]),
                      unread=sorted({str(w).strip().split(" ")[1] for s in results for w in s["warnings"]}))
    if trial["short"] or trial["index"] not in range(3):
        require(all(r["after"]==a["after"] for r in results),"weather_negative_changed")
        return settlement
    require(a["executed"]==c["executed"]==m["executed"] and a["creations"]==m["creations"]
            and a["picks"]==m["picks"], "weather_path_changed")
    made, = a["creations"]
    expected = deepcopy(c["after"])
    require(made["slot"]==sum(x["zone"]==made["zone"] for x in expected["cards"]),
            "weather_slot")
    expected["cards"].append(made)
    expected["cards"].sort(key=lambda x:x["id"])
    require(expected==m["after"], "unexpected_weather_delta")
    require(n["after"]==m["after"] and not n["watch_steps"] and
            all(q["name"]!=OBSERVE for q in n["entries"]) and a["capacity"]+1==p["capacity"]
            and p["creations"]==m["creations"] and n["creations"]==m["creations"]
            and p["watch_steps"]==a["watch_steps"] and p["executed"]==n["executed"]==a["executed"],
            "weather_tag_sensitivity")
    observer,changes = _subscriber(trial,data,a,m,autoplay=True)
    require((observer,changes)==_subscriber(trial,data,p,m,autoplay=False),"weather_projection_changed")
    repeated = sum(u["zone"]==made["zone"] and u["slot"]==made["slot"] for u in a["after"]["cards"])>1
    require(repeated==(p["after"]!=a["after"])==(observer=="draw_one" and bool(changes)),
            "weather_hand_index_ambiguous")
    settlement.update(choice=made["name"], observer=observer, changes=changes,
                      excluded_from_capacity=True, queue_empty=True, autoplay_verified=False,
                      repeated_slot=repeated, capacity=[a["capacity"],p["capacity"]],
                      slot_sensitive=repeated, without_autoplay=digest(p["after"]),
                      weather={k:made[k] for k in ("id","name","slot","owner","zone","cost")})
    return settlement


def _basis(sample):
    trial = sample["scene"]
    result = sample["settlement"]
    weather = result["weather"]
    # Compare source and destination by role, not by the local instance number of a deck head.
    normal = {k:result[k] for k in ("cost","steps","trigger_steps","offered","choice","observer","unread")}
    normal["changes"] = ["deck_top" if i==trial["owner"]*10+5 else i for i in result["changes"]]
    normal["hand_slot"] = weather["slot"] if weather else None
    normal["slot_sensitive"] = result.get("slot_sensitive")
    normal["capacity"] = result.get("capacity")
    return digest([dict(trial,owner=1),normal,sample["target"]])


def assess(t, data, results):
    key = t["observer"] or t["id"]
    event = OBSERVE if t["observer"] else t["event"]
    src = data["meta"][t["id"]]
    scene = dict(t,name=key,event=event,origin=src["event"])
    target = dict(event=event, source=32 if t["observer"] else 31,
                  entry=data["programs"][key]["entrypoints"][event], pc=src["pc"])
    receipt = dict(scene=scene,target=target,experiment=[[digest(r) for r in batch] for batch in results],
                   transition_observed=False,negative_verified=False,accepted=False,checked=False,
                   issues=[],settlement={},grade="red",eligible=False,output_verified=False,
                   effect_verified=False,counterOnly=False)
    try:
        require(len(results)==2 and results[0]==results[1], "weather_repetition")
        result = _contrast(t,data,results[0])
        positive = bool(result["choice"] and not t["foreign"])
        receipt.update(settlement=result, transition_observed=positive, checked=positive,
                       negative_verified=not positive)
        receipt["mirror_sha256"] = _basis(receipt)
        receipt["receipt_sha256"] = digest([result,receipt["experiment"]])
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        receipt["issues"] = [str(exc) or "weather_unconfirmed"]
    return receipt


def _receipt(s):
    return bool(s.get("receipt_sha256") and s["receipt_sha256"]==digest([s["settlement"],s["experiment"]])
                and len(s["experiment"])==2 and len(s["experiment"][0])==5
                and s["experiment"][0]==s["experiment"][1] and s.get("mirror_sha256")==_basis(s))


def validate(s, row):
    t, target, result = s["scene"],s["target"],s["settlement"]
    made = result["weather"]
    require(_receipt(s) and not t["muted"] and not t["foreign"] and not t["short"] and t["variant"]=="native"
            and t["name"]==row["id"] and target["entry"]==row["entries"][t["event"]]
            and target["source"]==(32 if t["observer"] else 31)
            and target["pc"]>0 and len(result["offered"])==len(set(result["offered"]))==3
            and 0<=t["index"]<3 and result["choice"]==result["offered"][t["index"]]==made["name"]
            and made["id"]>0 and made["slot"]>=0 and made["zone"]==_hand(t["owner"])
            and made["owner"]==t["owner"] and made["cost"]==0 and result["cost"]>0
            and result["steps"]>0 and result["active"]!=result["control"]!=result["muted"]
            and result["capacity"][1]==result["capacity"][0]+1 and result["excluded_from_capacity"]
            and result["queue_empty"] and not result["autoplay_verified"]
            and result["repeated_slot"]==result["slot_sensitive"]==(result["active"]!=result["without_autoplay"]),
            "weather_receipt_changed")
    if t["observer"]:
        require(target["event"]==OBSERVE and t["observer"]==t["name"] and result["trigger_steps"]
                and result["changes"] and result["active"]!=result["muted"],"weather_subscriber_missing")
    else:
        require(t["id"]==row["id"] and target["event"]==t["origin"]
                and result["cost"]==row["cost" if t["event"]==HAND else "operation_cost"],
                "weather_cost_changed")


def pair(group):
    groups = defaultdict(lambda:defaultdict(list))
    for s in group["samples"]:
        s.update(accepted=False,grade="red")
        t = s["scene"]
        groups[t["event"]][digest(dict(t,owner=1))].append(s)
    for event, pairs in groups.items():
        good = []
        for duo in pairs.values():
            require(len(duo)==2 and {s["scene"]["owner"] for s in duo}=={1,2},"weather_missing_mirror")
            if all(not s["issues"] and _receipt(s) for s in duo) and duo[0]["mirror_sha256"]==duo[1]["mirror_sha256"]:
                good.append(duo)
        positive = [duo for duo in good if all(s["checked"] and s["transition_observed"] for s in duo)]
        negative = [duo[0]["scene"] for duo in good if all(s["negative_verified"] for s in duo)]
        if ({duo[0]["scene"]["index"] for duo in positive}=={0,1,2}
            and {-1,3}<={t["index"] for t in negative} and any(t["short"] for t in negative)
            and (event!=OBSERVE or any(t["foreign"] for t in negative))):
            for duo in positive:
                for s in duo:
                    s.update(accepted=True,grade="yellow")
    n = sum(s["accepted"] for s in group["samples"])
    group.update(accepted=bool(n),accepted_count=n,counterOnly=False,ok=bool(n),
                 checked_count=sum(s["checked"] for s in group["samples"]))
