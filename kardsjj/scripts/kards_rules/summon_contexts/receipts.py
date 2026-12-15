"""Bind all writes to caller frames. Object references and integer IDs are different."""
from collections import Counter, defaultdict, deque

from ..bytecode import require
from ..outputs import _uses
from ..storage import digest
from ..turn_contexts.receipts import _static
from ..veteran_contexts.verification import _frames, _slot_signature, _unit
from . import fixtures as fx


READ = {"GetDeckByside","GetHandLocationBySide","GetAllCards","GetCardsInHandBySide","GetOppositeSide",
        "GetLocationCardBySide","GetCardFromID","GetAllUnitsOnBoard","GetAllCardsOnBoard",
        "GetCardsOnBoardBySide","GetTargetedCard","GetCustomName2Attributes","getTotalAttack",
        "getAndDecryptKredit","getTotalDefense","getKreditTempBuffAmount","IsUnit","IsInfantry",
        "IsBomber","IsLocatedInHand","IsLocatedInDeck","IsLocatedOnBoard","IsLocationFull","IsSameSideUnit",
        "IsTank","IsOrder","IsExile","ShowNotification","JSON_GetIntArray"}
ARRAYS = {"Array_Get","Array_Clear","Array_Length","Array_Add"}
PRIVATE = {"GetPlayFromHandDamage","GetHighestBomberAttack","CheckAndUpdateCost"}
ENUM = {"EnumCompareFaction","EnumCompareCardLocation"}
WRITE = {"DamageCard","ChangeAttack","ChangeDefense","ChangeOperationCost","ChangeKreditCost",
         "CustomAbilityAdd","FullyHealCard","SetCountdown","DiscardCardFromDeck","DiscardCardFromHand",
         "GetRandomCard","JSON_AddToIntArray","PersistCustomFields"} | fx.FUNCTIONS


def _steps(row, data):
    """A nested spawn runs a different program before the caller's output slot is filled."""
    programs = data["staged"]
    _frames(row, programs)
    frames = row["output_frames"]
    lookup = {r["start"]: r for r in row["receipts"]}
    private = {(p["source"], p["pc"], p["fn"]):p for p in row["private_calls"]}
    require(len(private) == len(row["private_calls"]) and len(lookup)==len(row["receipts"]), "duplicate_dispatch")
    require(not (Counter(c.split("(",1)[0] for c in row["calls"]) -
                 Counter(r["fn"] for r in row["receipts"] + row["private_calls"])), "unknown_invocation")
    require(row["state_issues"] == dict(Counter("<local-ran:"+p["fn"]+">" for p in private.values())),
            "unknown_engine_issue")
    written = defaultdict(deque)
    for out in row["outputs"] + row["missing"]:
        written[_slot_signature(out)].append(out)
    used = set()
    for pos, marker in enumerate(row["trace"], 1):
        if marker["kind"] != "step":
            require(marker["kind"]=="event", "unknown_signal")
            continue
        frame = min((f for f in frames if f["start"] < pos <= f["end"]), key=lambda f:f["end"]-f["start"])
        source, name = frame["source"], frame["name"]
        require(source == marker["source"] and _unit(row["after"],source)["name"]==name, "foreign_source")
        pg = programs[name]
        body = pg["locals"][frame["body"]] if frame["local"] else pg["steps"]
        step, = [s for s in body if s["i"]==s["bo"]==marker["pc"]]
        fn = marker.get("fn")
        require(step.get("fn")==fn, "different_instruction")
        if fn in ENUM:
            require(pos not in lookup and step["op"]=="math" and len(step["args"])==3
                    and step["outs"]==[dict(param=2,slot=step["args"][2]["var"])], "unbound_enum")
            if fn=="EnumCompareCardLocation":
                require(step["args"][1]==dict(int=7) and step["args"][0]["var"]=="location", "unknown_lane")
                results = [int(_unit(row["initial"],22)["zone"]!=7)]
            else:
                previous = lookup[pos-1]
                require(step["args"][1]==dict(int=4) and step["args"][0]["var"]=="faction"
                        and previous["fn"] in ("Array_Get","GetCardFromID"), "unknown_nation")
                card = _unit(row["initial"],previous["result"])
                results = [int(data["definitions"][card["name"]]["stats"]["faction"]!="Soviet")]
        elif fn in PRIVATE:
            local = private.pop((source, step["i"], fn))
            inner, = [f for f in frames if f["local"] and f["source"]==source and f["body"]==fn and f["start"]==pos]
            require(pg["local_inputs"][fn]==list(local["inputs"]) and pg["local_outputs"][fn]==list(local["outputs"])
                    and local["pos"]==inner["end"] and pos not in lookup, "unconfirmed_local_return")
            results = list(local["outputs"].values())
        elif pos in lookup:
            item = lookup[pos]
            actual = item["fn"]
            require(actual in READ | ARRAYS | WRITE and source==item["source"]
                    and (actual=="GetRandomCard" or item["consumed"]==0)
                    and (actual in fx.FUNCTIONS or item["end"]==pos) and pos <= item["end"] <= frame["end"],
                    "unverified_dispatch_"+actual)
            used.add(pos)
            if fn != actual:
                require(fn is None and actual in ARRAYS and step.get("src",{}).get("call")==actual,
                        "unbound_expression")
                continue
            results = item["result"] if len(step.get("outs",[]))>1 else [item["result"]]
        else:
            require(fn is None, "missing_dispatch")
            continue
        pins = step.get("outs",[])
        if fn==fx.HAND and not pins:
            pins = [dict(param=9,slot=step["args"][9]["var"])]
        if pins:
            require(len(pins)==len(results), "unconfirmed_output_count")
        for index, pin in enumerate(pins):
            out = written[source,step["i"],fn,pin["slot"],pin["param"]].popleft()
            if "value" not in out:
                require(results[index] is None, "missing_return_not_null")
                continue
            require(out["value"] is not None and digest(out["value"])==digest(out["result"])==digest(results[index]),
                    "incorrect_readback")
            if len(pins)>1:
                require(out["pos"]==pos and out["index"]==index and out["count"]==len(pins), "tuple_mismatch")
            if fn in fx.FUNCTIONS:
                require(out["is_integer"] and not out["is_object"] and type(out["value"]) is int,
                        "object_in_integer_slot")
    require(not any(written.values()) and used==lookup.keys() and not private, "unmatched_dispatch_or_slot")
    for item in row["variables"]:
        marker = row["trace"][item["pos"]-1]
        require(item["source"]==marker["source"]==31 and item["pc"]==marker["pc"]
                and digest(item["result"])==digest(item["value"])
                and any(s.get("dst")==item["slot"] and s.get("dst_scope")=="instance" and s["i"]==item["pc"]
                        for s in programs[row["scene"]["name"]]["steps"]), "unverified_variable")


def _target(row, scene, data):
    queries, exiles = row["target_queries"], row["exiles"]
    calls = [r for r in row["receipts"] if r["fn"]=="GetTargetedCard"]
    local = [r for r in row["output_frames"] if r["body"]=="CanPlayFromHand"]
    if not scene["receiver"]:
        require(not (queries or calls or exiles or local) and row["allowed"] is row["rejected"] is None,
                "unexpected_target_gate")
        return
    family, pack = scene["stimulus"], scene["pack"]
    query_ids = [22] if pack=="short" else [22,1,41,22,1,41,22]
    eligible = pack not in ("enemy","miss")
    require([q["target"] for q in queries]==query_ids and [q["direct"] for q in queries]==
            [True]+[False]*(len(query_ids)-1) and row["allowed"] is (eligible and pack!="short")
            and bool(row["rejected"]) is not row["allowed"], "wrong_target_gate")
    for call, query, frame in zip(calls, queries, local, strict=True):
        uid = query["target"]
        outs = query["outputs"]
        require(query["required"] and query["source"]==call["source"]==frame["source"]==31
                and frame["local"] and frame["start"]<call["start"]<=frame["end"]==query["pos"]
                and call["inputs"]==[31,None,None] and call["result"]==[True,uid]
                and set(outs)=={"canIt","reason","reasonParam1","reasonParam2","targetedCard"}
                and outs["targetedCard"]==uid and outs["canIt"] is (uid==22 and eligible)
                and not outs["reasonParam1"] and not outs["reasonParam2"]
                and bool(outs["reason"]) is not outs["canIt"], "unverified_target_declaration")
    require(row["setup"]==queries[0 if pack=="short" else 3]["pos"], "admission_not_observed")
    fields = [r for r in row["receipts"] if r["fn"]=="IsExile"]
    if family=="exile":
        require(len(fields)==len(exiles)==(0 if pack=="enemy" else 1 if pack=="short" else 3),
                "exile_not_checked")
    else:
        require(not (fields or exiles), "unexpected_exile")
    for call, item in zip(fields, exiles, strict=True):
        witness = _unit(row["initial"],22)["name"]
        p = data["profiles"][witness]
        require(call["subject"]==item["id"]==22 and item["key"]==witness and item["prior"] is False
                and item["use_field"] and item["exile_code"]==p.get("exile_code")
                and item["exile_faction"]==p.get("exile_faction")==data["exile"]["hosts"].get(witness)
                and call["result"] is item["actual"] is bool(item["exile_code"]), "invalid_exile_derivation")


def inspect(row, scene, data):
    require(digest(row["scene"])==digest(scene) and row["limit"]==9 and not any(row[k] for k in
            ("error","waiting","stop_further_actions","faults","unimplemented_calls","unsupported_ops",
             "variant_fallbacks","truncated","reveals","draw_checks")), "incomplete_engine")
    require(digest(scene)==digest(dict(fx._case(scene["name"],data,scene["pack"]),
                                       owner=scene["owner"],enabled=scene["enabled"])), "unbound_scene")
    _steps(row,data)
    _target(row,scene,data)
    denied = scene["pack"]=="short" or scene["receiver"] and scene["pack"] in ("enemy","miss")
    require(row["acted"] is row["legal"] is (not denied), "invalid_play_admission")
    frames = [f for f in row["output_frames"] if not f["local"] and f["body"]==fx.PLAY]
    if denied:
        require(row["reason"]==("kredit 不足" if scene["pack"]=="short" else "no_legal_play_target")
                and not (frames or row["windows"] or row["created"] or row["movements"])
                and digest(row["before"])==digest(row["after"]) and len(row["history"])==row["actions"],
                "mutation_after_denial")
        return None
    window, = row["windows"]
    start,end = window["start"],window["end"]
    require(not row["reason"] and end==len(row["trace"]) and start>=row["setup"]
            and (start==row["target_queries"][-1]["pos"] if scene["receiver"] else start==row["setup"]),
            "invalid_play_window")
    if scene["enabled"]:
        frame, = frames
        require(frame["source"]==31 and frame["start"]==start and frame["end"]==end
                and row["trace"][start]["pc"]==data["predicates"][scene["name"]]["entry"],
                "wrong_play_callback")
    else:
        require(not frames and start==end and digest(window["before"])==digest(window["after"]),
                "withheld_callback_ran")
    return window


def _without_spawns(row):
    return dict(row,evidence=[r for r in row["evidence"] if r["fn"] not in fx.FUNCTIONS])


def repair(row, trials, data, helpers):
    """Every unknown scalar needs both a static unread proof and an identical dual-value replay."""
    from ..turn_contexts.receipts import repair as common_repair
    for trial in trials:
        require([r for r in trial["evidence"] if r["fn"] in fx.FUNCTIONS]==row["evidence"],
                "different_spawn_in_trial")
    baseline = _without_spawns(row)
    values = [_without_spawns(t) for t in trials]
    healing = [x for x in row["outputs"] if x["fn"]=="FullyHealCard"]
    if healing:
        original, = healing
        pg = data["programs"][row["scene"]["name"]]
        slot = original["slot"]
        require(len(values)==3 and not baseline["evidence"] and not row["missing"] and not row["diagnostics"]
                and original["source"]==31 and original["param"]==2 and not original["is_integer"]
                and Counter(_uses(pg))[slot]==1 and slot not in pg.get("instance_defaults",{})
                and all(slot not in fields for k in ("local_inputs","local_outputs")
                        for fields in pg.get(k,{}).values()),"unconfirmed_heal_output")
        for arm in values:
            changed, = [x for x in arm["outputs"] if x["fn"]=="FullyHealCard"]
            amount = row["scene"]["amount"]
            normalized = dict(arm,outputs=[original if x is changed else x for x in arm["outputs"]])
            require(type(amount) is int and amount>0 and original["value"]==original["result"]==[amount]
                    and changed==dict(original,is_integer=True,result=amount,value=amount)
                    and digest(normalized)==digest(baseline), "heal_result_used")
        return [dict(fn=original["fn"],slot=slot,pc=original["pc"],param=2,basis="unused_singleton_scalar",
                     amount=row["scene"]["amount"],output_verified=False)]
    if all(x["source"]==31 for x in row["missing"]):
        return common_repair(baseline,values,data,helpers)
    miss, = row["missing"]
    fn = miss["fn"]
    require(not baseline["evidence"] and fn=="ChangeKreditCost" and miss["source"]==7001
            and row["diagnostics"]==[f"[!] {fn} 返回 null，输出槽未写入"]
            and len(values)==3 and digest(values[0])==digest(values[2]), "unknown_secondary_warning")
    name = _unit(row["after"],7001)["name"]
    require(_static(miss,data["programs"][name],data["proofs"][name],helpers)=="bool",
            "unchecked_child_result")
    for value, trial in zip((False,True),values[:2],strict=True):
        observed, = trial["evidence"]
        result, = [o for o in trial["outputs"] if _slot_signature(o)==_slot_signature(miss)]
        original = dict(trial,evidence=[],outputs=[o for o in trial["outputs"] if o is not result],
                        missing=row["missing"],diagnostics=row["diagnostics"])
        require(not trial["missing"] and not trial["diagnostics"] and digest(original)==digest(baseline)
                and observed["source"]==7001 and observed["fn"]==fn and observed["original_null"]
                and observed["forced"] is result["value"] is result["result"] is value,
                "secondary_result_changes_execution")
    return [dict(miss,basis="unread_dual")]
